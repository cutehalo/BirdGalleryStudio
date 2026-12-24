"""Standalone PySide6 App: Modular Infinite-Stacking Clay Bird Collection Shelf.

v4 Standalone Demo Features:
1. Paste-to-Generate by Bird Checklist ("按名录生成"):
   - Paste any bird list (newline, comma, Chinese comma, tab, numbered lists, counts like "3只")
     to instantly generate a custom shelf of only those species in pasted order.
   - Smart matching against local clay model library (exact stem, prefix-stripped stem, and
     Chinese/English/Latin taxonomy aliases via sticker_aliases.json) with live matched/missing
     preview and one-click copy of missing species.
   - Automatically remembers your clay model library folder across restarts (`clay_shelf_config.json`).
2. Per-Model Precision Fine-Tuning ("位置微调模式") with Alignment Guides & 4-Corner Scale Handles:
   - Grounded ledge placement, horizontal baseline, height guide, slot centerlines, drag to move,
     drag corners to scale (bottom-anchored, zero flicker), arrow-key nudge, auto-saved to `clay_offsets.json`.
3. High-Resolution Gallery Image Export ("导出图片") & Non-Destructive 512px WebP Batch Optimizer.
"""

from __future__ import annotations

import json
import math
import os
import re
import subprocess
import sys
import time
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

import numpy as np
from PIL import Image
from PySide6.QtCore import (
    QObject,
    QPointF,
    QRect,
    QRectF,
    QRunnable,
    QSize,
    Qt,
    QThreadPool,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QBrush,
    QColor,
    QCursor,
    QFont,
    QFontMetrics,
    QIcon,
    QImage,
    QKeyEvent,
    QLinearGradient,
    QPainter,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressDialog,
    QPushButton,
    QScrollArea,
    QSlider,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from clay_birdtrace_audit import (
    BirdTraceAuditDialog,
    TaxonomyIndex,
    auto_find_birdtrace_dir,
)


def _bundle_root() -> Path:
    """Read-only resource root (PyInstaller _MEIPASS when frozen, else script parent)."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(getattr(sys, "_MEIPASS"))
    return Path(__file__).resolve().parent


def _app_data_root() -> Path:
    """Writable directory next to the .exe (or script folder in dev mode) for config persistence."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent / "clay_shelf_assets"


BUNDLE_ROOT = _bundle_root()
ASSET_DIR = BUNDLE_ROOT / "clay_shelf_assets"
DEFAULT_SHELF_PATH = ASSET_DIR / "shelf_unit.jpg"
DEFAULT_OWL_PATH = ASSET_DIR / "barn_owl_clay.png"
APP_CONFIG_PATH = _app_data_root() / "clay_shelf_config.json"


def _resolve_alias_json() -> Optional[Path]:
    candidates = [
        ASSET_DIR / "sticker_aliases.json",
        BUNDLE_ROOT / "data" / "sticker_aliases.json",
        Path(__file__).resolve().parent.parent / "data" / "sticker_aliases.json",
    ]
    for p in candidates:
        if p.is_file():
            return p
    return None


def _resolve_icon_path() -> Optional[Path]:
    candidates = [
        ASSET_DIR / "app_icon.ico",
        BUNDLE_ROOT / "data" / "app_icon.ico",
        Path(__file__).resolve().parent.parent / "data" / "app_icon.ico",
    ]
    for p in candidates:
        if p.is_file():
            return p
    return None


# Exact pixel anatomy measured on shelf_unit.jpg (2000 x 500)
SHELF_SRC_W = 2000
SHELF_SRC_H = 500
SHELF_TOP_PLANK_H = 40          # y=0..40 front face of top oak plank
SHELF_REPEAT_START_Y = 40       # rows >= 1 slice from y=40..500 (shared divider plank!)
SHELF_REPEAT_H = SHELF_SRC_H - SHELF_REPEAT_START_Y  # 460px
SHELF_INNER_TOP_Y = 63          # back wall starts here
SHELF_SURFACE_BACK_Y = 435      # top surface of bottom shelf begins
SHELF_SURFACE_FRONT_Y = 460     # front edge of bottom shelf begins
SHELF_LEDGER_STAND_Y = 458      # firmly grounded near front lip of the oak ledge (like Fig 1)
SHELF_LEFT_CAP = 110            # 9-slice left oak stile + inner bevel + corner AO
SHELF_RIGHT_CAP = 110           # 9-slice right oak stile + inner bevel + corner AO
SHELF_INNER_LEFT_X = 86         # safe inner margin for birds on left
SHELF_INNER_RIGHT_X = 1914      # safe inner margin for birds on right


@dataclass
class ClaySpecies:
    """Metadata + resolution-independent manual fine-tuning offsets for one bird specimen."""

    species_id: str
    cn_name: str
    en_name: str
    family: str
    image_path: str
    collected: bool = True
    collected_date: str = "2026-12-21"
    photo_count: int = 12
    size_scale: float = 0.96
    flip_x: bool = False
    # Resolution-independent user alignment nudges:
    offset_x: float = 0.0       # fraction of slot_w (-0.40 .. +0.40)
    offset_y: float = 0.0       # fraction of cavity_h (-0.30 .. +0.30, + = down)
    custom_scale: float = 1.0   # user scale multiplier (0.50 .. 1.60)

    def offset_key(self) -> str:
        """Stable key used in clay_offsets.json (filename stem for real library models)."""
        if self.image_path and Path(self.image_path) != DEFAULT_OWL_PATH:
            return Path(self.image_path).stem
        return self.species_id


@dataclass
class ProcessedClaySprite:
    """Trimmed & analyzed clay figurine ready for crisp high-DPI rendering."""

    source_path: str
    trimmed_rgba: Image.Image
    aspect_ratio: float
    base_x0_ratio: float
    base_x1_ratio: float
    base_center_ratio: float


DEMO_SPECIES_CATALOG: List[Tuple[str, str, str, float]] = [
    ("仓鸮", "Barn Owl", "草鸮科", 0.98),
    ("普通翠鸟", "Common Kingfisher", "翠鸟科", 0.84),
    ("戴胜", "Eurasian Hoopoe", "戴胜科", 0.92),
    ("北长尾山雀", "Long-tailed Tit", "长尾山雀科", 0.78),
    ("红胁蓝尾鸲", "Red-flanked Bluetail", "鹟科", 0.82),
    ("仙八色鸫", "Fairy Pitta", "八色鸫科", 0.88),
    ("栗喉蜂虎", "Blue-tailed Bee-eater", "蜂虎科", 0.90),
    ("寿带", "Indian Paradise Flycatcher", "王鹟科", 0.94),
    ("红嘴蓝鹊", "Red-billed Blue Magpie", "鸦科", 0.96),
    ("斑头鸺鹠", "Asian Barred Owlet", "鸱鸮科", 0.90),
    ("暗绿绣眼鸟", "Swinhoe's White-eye", "绣眼鸟科", 0.76),
    ("黄腹山雀", "Yellow-bellied Tit", "山雀科", 0.80),
    ("北红尾鸲", "Daurian Redstart", "鹟科", 0.83),
    ("白鹡鸰", "White Wagtail", "鹡鸰科", 0.85),
    ("红耳鹎", "Red-whiskered Bulbul", "鹎科", 0.86),
    ("大斑啄木鸟", "Great Spotted Woodpecker", "啄木鸟科", 0.91),
    ("太平鸟", "Bohemian Waxwing", "太平鸟科", 0.88),
    ("灰喜鹊", "Azure-winged Magpie", "鸦科", 0.93),
    ("黑枕黄鹂", "Black-naped Oriole", "黄鹂科", 0.90),
    ("赤红山椒鸟", "Scarlet Minivet", "山椒鸟科", 0.89),
    ("鸳鸯", "Mandarin Duck", "鸭科", 0.95),
    ("黑翅长脚鹬", "Black-winged Stilt", "反嘴鹬科", 0.98),
    ("白鹭", "Little Egret", "鹭科", 1.00),
    ("夜鹭", "Black-crowned Night Heron", "鹭科", 0.97),
    ("红隼", "Common Kestrel", "隼科", 0.96),
    ("雕鸮", "Eurasian Eagle-Owl", "鸱鸮科", 1.00),
    ("蓝喉歌鸲", "Bluethroat", "鹟科", 0.82),
    ("棕头鸦雀", "Vinous-throated Parrotbill", "鸦雀科", 0.77),
    ("红交嘴雀", "Red Crossbill", "燕雀科", 0.83),
    ("锡嘴雀", "Hawfinch", "燕雀科", 0.86),
    ("红腹灰雀", "Eurasian Bullfinch", "燕雀科", 0.85),
    ("蓝翡翠", "Black-capped Kingfisher", "翠鸟科", 0.92),
    ("冠鱼狗", "Crested Kingfisher", "翠鸟科", 0.96),
    ("斑鱼狗", "Pied Kingfisher", "翠鸟科", 0.93),
    ("叉尾太阳鸟", "Fork-tailed Sunbird", "太阳鸟科", 0.76),
    ("银喉长尾山雀", "Silver-throated Bushtit", "长尾山雀科", 0.78),
]


# ---- Checklist Parsing & Smart Species Library Matching ----

_LEADING_NUM_RE = re.compile(r"^\s*(?:[\(\[（【]?\d+[\)\]）】]?[\.\、\-\s:：]+|\d+\s+)")
_TRAILING_COUNT_RE = re.compile(
    r"(?:[\s\t]+(?:[xX×\*]?\s*\d+\s*(?:只|羽|对|群|ind\.?)?|\(\d+\)|（\d+）)|[xX×\*]\s*\d+)\s*$"
)
_FILE_PREFIX_RE = re.compile(r"^\s*\d+[\s_\-\.]+")
_CN_EXTRACT_RE = re.compile(r"[\u4e00-\u9fff·䴙䴘鹲䴕䴓䳭鸺鹠鹀鹨鹡鸰鹬鸻鳽]+")


def _norm_token(s: str) -> str:
    return re.sub(r"[\s_\-\.\(\)（）【】\[\]'\"]+", "", s.strip()).lower()


def parse_bird_checklist_text(text: str, deduplicate: bool = True) -> List[str]:
    """Parse pasted bird checklist text from WeChat/Excel/BirdReport/eBird into clean species names."""
    results: List[str] = []
    seen: Set[str] = set()
    # Split on newlines, Chinese/English commas, Chinese enumeration comma, semicolons, tabs
    raw_tokens = re.split(r"[\r\n,，、;；\t]+", text or "")
    for raw in raw_tokens:
        s = raw.strip()
        if not s:
            continue
        # Strip leading list numbering like "1. ", "001、", "(2) "
        s = _LEADING_NUM_RE.sub("", s).strip()
        # Strip trailing observation counts like " 3", "×2", " 5只", "(2)"
        s = _TRAILING_COUNT_RE.sub("", s).strip()
        # Strip common bullet markers
        s = s.lstrip("•·-—* ").strip()
        if not s:
            continue
        # If a line is purely space-separated Chinese bird names (e.g. "仓鸮 普通翠鸟 戴胜"), split them!
        sub_items = [s]
        if " " in s and re.fullmatch(r"[\u4e00-\u9fff·䴙䴘鹲䴕䴓䳭鸺鹠鹀鹨鹡鸰鹬鸻鳽\s]+", s):
            sub_items = [tok.strip() for tok in s.split() if tok.strip()]

        for item in sub_items:
            if item.isdigit() or item in ("鸟种", "中文名", "物种", "名称", "数量", "备注", "Species", "Common Name"):
                continue
            key = _norm_token(item)
            if deduplicate and key in seen:
                continue
            seen.add(key)
            results.append(item)
    return results


class ClayLibraryIndex:
    """Fast matcher mapping pasted bird names to clay model files in a local folder."""

    def __init__(self) -> None:
        self.folder: Optional[Path] = None
        self.files: List[Path] = []
        self._exact: Dict[str, Path] = {}
        self._normalized: Dict[str, Path] = {}
        self._by_sci: Dict[str, Path] = {}

        # Load taxonomy alias table (CN/EN/Latin -> canonical scientific id)
        self._name_to_sci: Dict[str, str] = {}
        self._load_aliases()

    def _load_aliases(self) -> None:
        alias_path = _resolve_alias_json()
        if alias_path is None:
            return
        try:
            data = json.loads(alias_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                for section in ("by_cn", "by_en", "by_sci", "aliases"):
                    sub = data.get(section)
                    if isinstance(sub, dict):
                        for k, sci in sub.items():
                            if isinstance(k, str) and isinstance(sci, str):
                                self._name_to_sci[_norm_token(k)] = sci.lower()
                                self._name_to_sci[_norm_token(sci)] = sci.lower()
        except Exception:
            pass

    def load_folder(self, folder: Path) -> int:
        self.folder = folder
        self.files = []
        self._exact.clear()
        self._normalized.clear()
        self._by_sci.clear()

        if not folder.is_dir():
            return 0

        found: List[Path] = []
        try:
            with os.scandir(folder) as it:
                for entry in it:
                    if not entry.is_file():
                        continue
                    ext = os.path.splitext(entry.name)[1].lower()
                    if ext in (".png", ".webp"):
                        found.append(Path(entry.path))
        except Exception:
            return 0

        found.sort(key=lambda p: p.name.lower())
        self.files = found

        for fpath in found:
            stem = fpath.stem.strip()
            low = stem.lower()
            self._exact.setdefault(low, fpath)

            stripped = _FILE_PREFIX_RE.sub("", stem).strip()
            for candidate in (stem, stripped):
                nk = _norm_token(candidate)
                if nk:
                    self._normalized.setdefault(nk, fpath)
                sci = self._name_to_sci.get(nk)
                if sci:
                    self._by_sci.setdefault(sci, fpath)

            # Also index pure Chinese substring if filename is e.g. "012_普通翠鸟_CommonKingfisher"
            cn_parts = _CN_EXTRACT_RE.findall(stripped)
            if cn_parts:
                cn_main = max(cn_parts, key=len)
                nk_cn = _norm_token(cn_main)
                if nk_cn:
                    self._normalized.setdefault(nk_cn, fpath)
                    sci = self._name_to_sci.get(nk_cn)
                    if sci:
                        self._by_sci.setdefault(sci, fpath)

        return len(self.files)

    def match(self, query: str) -> Optional[Path]:
        if not self.files:
            return None
        q = query.strip()
        if not q:
            return None

        # 1. Exact stem match
        hit = self._exact.get(q.lower())
        if hit is not None:
            return hit

        # 2. Normalized match (ignores spaces/underscores/leading numbering)
        nq = _norm_token(q)
        hit = self._normalized.get(nq)
        if hit is not None:
            return hit

        # 3. Taxonomy alias match (e.g. Zheng4 vs AviList, English vs Chinese, Latin vs Chinese)
        sci = self._name_to_sci.get(nq)
        if sci:
            hit = self._by_sci.get(sci)
            if hit is not None:
                return hit

        # 4. If query mixes Chinese + English (e.g. "普通翠鸟 Common Kingfisher"), try Chinese part
        cn_parts = _CN_EXTRACT_RE.findall(q)
        if cn_parts:
            cn_main = max(cn_parts, key=len)
            nk_cn = _norm_token(cn_main)
            hit = self._normalized.get(nk_cn)
            if hit is not None:
                return hit
            sci = self._name_to_sci.get(nk_cn)
            if sci:
                hit = self._by_sci.get(sci)
                if hit is not None:
                    return hit

        return None


def _pil_rgba_to_qimage(img: Image.Image) -> QImage:
    """Thread-safe conversion from PIL RGBA Image to detached QImage."""
    if img.mode != "RGBA":
        img = img.convert("RGBA")
    data = img.tobytes("raw", "RGBA")
    qimg = QImage(data, img.width, img.height, img.width * 4, QImage.Format.Format_RGBA8888)
    return qimg.copy()


def _trim_and_analyze_image(path: str, max_h: int = 360) -> Optional[ProcessedClaySprite]:
    """Decode, fast-trim transparent borders, measure pedestal base, and downscale cleanly."""
    if not os.path.isfile(path):
        return None
    with Image.open(path) as raw:
        im = raw.convert("RGBA")
        pre_cap = max(1024, int(max_h * 1.5))
        if max(im.width, im.height) > pre_cap:
            scale_pre = pre_cap / float(max(im.width, im.height))
            im = im.resize(
                (max(1, int(round(im.width * scale_pre))), max(1, int(round(im.height * scale_pre)))),
                Image.Resampling.BILINEAR,
            )

        arr = np.array(im)
        alpha = arr[:, :, 3]
        mask = alpha > 18
        if not np.any(mask):
            return None

        row_has = mask.any(axis=1)
        col_has = mask.any(axis=0)
        y_idx = np.flatnonzero(row_has)
        x_idx = np.flatnonzero(col_has)
        pad = 2
        x0 = max(0, int(x_idx[0]) - pad)
        x1 = min(im.width - 1, int(x_idx[-1]) + pad)
        y0 = max(0, int(y_idx[0]) - pad)
        # Zero bottom padding so the actual lowest wood-slice bark pixel rests directly on the shelf!
        y1 = int(y_idx[-1])

        cropped = im.crop((x0, y0, x1 + 1, y1 + 1))
        cw, ch = cropped.size

        crop_mask = mask[y0 : y1 + 1, x0 : x1 + 1]
        band_start = max(0, int(ch * 0.965))
        bcols = np.flatnonzero(crop_mask[band_start:, :].any(axis=0))
        if len(bcols) >= 4:
            bx0 = float(bcols[0]) / max(1, cw)
            bx1 = float(bcols[-1]) / max(1, cw)
        else:
            bx0, bx1 = 0.20, 0.80
        bcenter = (bx0 + bx1) * 0.5

        if ch > max_h:
            new_w = max(1, int(round(cw * (max_h / ch))))
            cropped = cropped.resize((new_w, max_h), Image.Resampling.LANCZOS)

        return ProcessedClaySprite(
            source_path=path,
            trimmed_rgba=cropped,
            aspect_ratio=cw / max(1.0, float(ch)),
            base_x0_ratio=bx0,
            base_x1_ratio=bx1,
            base_center_ratio=bcenter,
        )


class _DecodeSignals(QObject):
    ready = Signal(str, object, object)


class _AsyncSpriteTask(QRunnable):
    """Background worker that decodes & resizes a clay figurine off the GUI thread."""

    def __init__(
        self,
        path: str,
        bucket_h: int,
        flip_x: bool,
        silhouette: bool,
        master: Optional[ProcessedClaySprite],
        signals: _DecodeSignals,
    ) -> None:
        super().__init__()
        self.path = path
        self.bucket_h = bucket_h
        self.flip_x = flip_x
        self.silhouette = silhouette
        self.master = master
        self.signals = signals
        self.setAutoDelete(True)

    def run(self) -> None:
        key_str = f"{self.path}|{self.bucket_h}|{int(self.flip_x)}|{int(self.silhouette)}"
        try:
            sprite = self.master or _trim_and_analyze_image(self.path, max_h=360)
            if sprite is None:
                self.signals.ready.emit(key_str, None, None)
                return
            img = sprite.trimmed_rgba
            if self.flip_x:
                img = img.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
            new_w = max(1, int(round(img.width * (self.bucket_h / img.height))))
            resized = img.resize((new_w, self.bucket_h), Image.Resampling.LANCZOS) if img.height != self.bucket_h else img
            if self.silhouette:
                arr = np.array(resized)
                a = (arr[:, :, 3].astype(np.float32) * 0.16).astype(np.uint8)
                arr[:, :, 0] = 158
                arr[:, :, 1] = 142
                arr[:, :, 2] = 122
                arr[:, :, 3] = a
                resized = Image.fromarray(arr, mode="RGBA")
            qimg = _pil_rgba_to_qimage(resized)
            self.signals.ready.emit(key_str, sprite, qimg)
        except Exception:
            self.signals.ready.emit(key_str, None, None)


class ClaySpriteCache(QObject):
    """Non-blocking async sprite cache with true LRU eviction and zero-flicker resize fallback."""

    sprite_ready = Signal(str)

    def __init__(self, max_masters: int = 1600, max_scaled: int = 1200) -> None:
        super().__init__()
        self._max_masters = max_masters
        self._max_scaled = max_scaled
        self._masters: OrderedDict[str, ProcessedClaySprite] = OrderedDict()
        self._scaled: OrderedDict[str, QPixmap] = OrderedDict()
        self._latest_for_variant: Dict[Tuple[str, bool, bool], QPixmap] = {}
        self._inflight: Set[str] = set()
        self._failed: Set[str] = set()

        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(min(6, max(2, (os.cpu_count() or 4) - 1)))

        self._signals = _DecodeSignals()
        self._signals.ready.connect(self._on_decoded)

    def _on_decoded(self, key_str: str, sprite: Optional[ProcessedClaySprite], qimg: Optional[QImage]) -> None:
        self._inflight.discard(key_str)
        if sprite is None or qimg is None or qimg.isNull():
            path = key_str.split("|", 1)[0]
            self._failed.add(path)
            return

        self._masters[sprite.source_path] = sprite
        self._masters.move_to_end(sprite.source_path)
        while len(self._masters) > self._max_masters:
            self._masters.popitem(last=False)

        pix = QPixmap.fromImage(qimg)
        self._scaled[key_str] = pix
        self._scaled.move_to_end(key_str)
        parts = key_str.split("|")
        if len(parts) == 4:
            self._latest_for_variant[(parts[0], parts[2] == "1", parts[3] == "1")] = pix
        while len(self._scaled) > self._max_scaled:
            self._scaled.popitem(last=False)

        self.sprite_ready.emit(sprite.source_path)

    def get_pixmap_async(
        self,
        path: str,
        target_phys_h: int,
        flip_x: bool = False,
        silhouette: bool = False,
        sync_if_missing: bool = False,
    ) -> Optional[Tuple[QPixmap, ProcessedClaySprite]]:
        if not path:
            return None
        norm_path = str(Path(path).resolve())
        if norm_path in self._failed:
            return None

        if sync_if_missing:
            req_h = max(48, min(960, int(round(target_phys_h))))
            master = self._masters.get(norm_path)
            if master is None or master.trimmed_rgba.height < req_h:
                sprite = _trim_and_analyze_image(norm_path, max_h=max(560, req_h))
                if sprite is None:
                    return None
            else:
                sprite = master
            img = sprite.trimmed_rgba
            if flip_x:
                img = img.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
            new_w = max(1, int(round(img.width * (req_h / img.height))))
            resized = img.resize((new_w, req_h), Image.Resampling.LANCZOS) if img.height != req_h else img
            if silhouette:
                arr = np.array(resized)
                arr[:, :, 3] = (arr[:, :, 3].astype(np.float32) * 0.16).astype(np.uint8)
                arr[:, :, 0], arr[:, :, 1], arr[:, :, 2] = 158, 142, 122
                resized = Image.fromarray(arr, mode="RGBA")
            return QPixmap.fromImage(_pil_rgba_to_qimage(resized)), sprite

        bucket_h = max(48, min(360, int(round(target_phys_h / 16.0) * 16)))
        key_str = f"{norm_path}|{bucket_h}|{int(flip_x)}|{int(silhouette)}"

        pix = self._scaled.get(key_str)
        master = self._masters.get(norm_path)
        if pix is not None and master is not None:
            self._scaled.move_to_end(key_str)
            self._masters.move_to_end(norm_path)
            return pix, master

        if key_str not in self._inflight and len(self._inflight) < 48:
            self._inflight.add(key_str)
            task = _AsyncSpriteTask(
                path=norm_path,
                bucket_h=bucket_h,
                flip_x=flip_x,
                silhouette=silhouette,
                master=master,
                signals=self._signals,
            )
            self._pool.start(task)

        fallback_pix = self._latest_for_variant.get((norm_path, flip_x, silhouette))
        if fallback_pix is not None and master is not None:
            return fallback_pix, master
        return None

    def clear_pending_queue(self) -> None:
        self._pool.clear()
        self._inflight.clear()


class ModularShelfRenderer:
    """Renders seamless 9-slice modular oak shelf rows from shelf_unit.jpg."""

    def __init__(self, shelf_path: Path) -> None:
        self._src_pix = QPixmap(str(shelf_path))
        if self._src_pix.isNull():
            raise FileNotFoundError(f"Missing shelf image: {shelf_path}")
        self._row_cache: Dict[Tuple[int, int, bool], QPixmap] = {}

    def get_row_pixmap(self, width_px: int, row_height_px: int, is_top_row: bool) -> QPixmap:
        key = (width_px, row_height_px, is_top_row)
        cached = self._row_cache.get(key)
        if cached is not None:
            return cached

        src_y = 0 if is_top_row else SHELF_REPEAT_START_Y
        src_h = SHELF_SRC_H if is_top_row else SHELF_REPEAT_H

        scale_y = row_height_px / float(src_h)
        cap_l_dst = max(14, int(round(SHELF_LEFT_CAP * scale_y)))
        cap_r_dst = max(14, int(round(SHELF_RIGHT_CAP * scale_y)))
        mid_dst_w = max(1, width_px - cap_l_dst - cap_r_dst)

        out = QPixmap(width_px, row_height_px)
        out.fill(Qt.GlobalColor.transparent)
        p = QPainter(out)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        p.drawPixmap(
            QRect(0, 0, cap_l_dst, row_height_px),
            self._src_pix,
            QRect(0, src_y, SHELF_LEFT_CAP, src_h),
        )
        p.drawPixmap(
            QRect(cap_l_dst, 0, mid_dst_w, row_height_px),
            self._src_pix,
            QRect(SHELF_LEFT_CAP, src_y, SHELF_SRC_W - SHELF_LEFT_CAP - SHELF_RIGHT_CAP, src_h),
        )
        p.drawPixmap(
            QRect(cap_l_dst + mid_dst_w, 0, cap_r_dst, row_height_px),
            self._src_pix,
            QRect(SHELF_SRC_W - SHELF_RIGHT_CAP, src_y, SHELF_RIGHT_CAP, src_h),
        )

        if not is_top_row:
            p.setPen(QPen(QColor(92, 62, 34, 28), 1))
            p.drawLine(0, 0, cap_l_dst, 0)
            p.drawLine(width_px - cap_r_dst, 0, width_px, 0)

        p.end()

        if len(self._row_cache) > 24:
            self._row_cache.clear()
        self._row_cache[key] = out
        return out


class ChecklistGenerateDialog(QDialog):
    """Paste any bird species checklist to generate a custom clay shelf immediately."""

    choose_library_requested = Signal()

    def __init__(
        self,
        library: ClayLibraryIndex,
        initial_text: str = "",
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._library = library
        self._matched: List[Tuple[str, Optional[Path]]] = []
        self._missing_names: List[str] = []

        self.setWindowTitle("按鸟种名录生成粘土收藏架")
        self.resize(620, 560)
        self.setStyleSheet(
            """
            QDialog { background-color: #FAF7F2; color: #2E261E; }
            QLabel { font-size: 13px; color: #3A2F24; }
            QFrame#LibStrip {
                background-color: #F4EFE6;
                border: 1px solid #E0D5C5;
                border-radius: 8px;
            }
            QPlainTextEdit {
                background-color: #FFFFFF;
                border: 1px solid #D5C8B7;
                border-radius: 8px;
                padding: 8px 10px;
                font-size: 13px;
                color: #261E17;
            }
            QPlainTextEdit:focus { border: 1.5px solid #2E5F4D; }
            QLabel#MatchSummary {
                background-color: #EEF5F2;
                color: #1F5B47;
                border: 1px solid #C6DFD5;
                border-radius: 8px;
                padding: 6px 12px;
                font-size: 12px;
                font-weight: 600;
            }
            QLabel#MissingBox {
                background-color: #FFF7F0;
                color: #8F4F24;
                border: 1px solid #ECCEB6;
                border-radius: 8px;
                padding: 6px 10px;
                font-size: 12px;
            }
            QPushButton {
                background-color: #FFFFFF;
                border: 1px solid #D5C8B7;
                border-radius: 7px;
                padding: 6px 13px;
                font-size: 12px;
                font-weight: 600;
                color: #3B3026;
            }
            QPushButton:hover { background-color: #F2EBE0; }
            QPushButton#GenBtn {
                background-color: #2E5F4D;
                color: #FFFFFF;
                border: none;
                padding: 8px 20px;
                font-size: 13px;
            }
            QPushButton#GenBtn:hover { background-color: #244D3E; }
            QPushButton#GenBtn:disabled { background-color: #A7B8B0; }
            QCheckBox { font-size: 12px; color: #46392C; }
            """
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        # 1. Model Library Banner
        lib_strip = QFrame()
        lib_strip.setObjectName("LibStrip")
        ls_lay = QHBoxLayout(lib_strip)
        ls_lay.setContentsMargins(12, 8, 12, 8)
        self._lib_lbl = QLabel()
        self._lib_lbl.setWordWrap(True)
        btn_pick_lib = QPushButton("选择 / 切换模型库文件夹")
        btn_pick_lib.clicked.connect(self._on_pick_library)
        ls_lay.addWidget(self._lib_lbl, 1)
        ls_lay.addWidget(btn_pick_lib)
        root.addWidget(lib_strip)

        # 2. Input Header + Quick Paste Helpers
        hdr = QHBoxLayout()
        hdr.addWidget(QLabel("粘贴鸟类名录（支持每行一种、逗号/顿号/空格分隔，自动去除序号与数量）："))
        hdr.addStretch(1)
        btn_paste = QPushButton("从剪贴板粘贴")
        btn_paste.clicked.connect(self._paste_from_clipboard)
        btn_sample = QPushButton("填入示例")
        btn_sample.clicked.connect(self._fill_sample)
        btn_clear = QPushButton("清空")
        btn_clear.clicked.connect(lambda: self._editor.clear())
        hdr.addWidget(btn_paste)
        hdr.addWidget(btn_sample)
        hdr.addWidget(btn_clear)
        root.addLayout(hdr)

        # 3. Text Editor
        self._editor = QPlainTextEdit()
        self._editor.setPlaceholderText(
            "直接在此粘贴鸟类名录，例如：\n"
            "1. 仓鸮 1\n"
            "2. 普通翠鸟 2只\n"
            "3. 戴胜、红胁蓝尾鸲、北长尾山雀\n"
            "（支持从观鸟记录中心、Excel、微信或备忘录直接整段复制粘贴）"
        )
        if initial_text:
            self._editor.setPlainText(initial_text)
        self._editor.textChanged.connect(self._update_match_preview)
        root.addWidget(self._editor, 1)

        # 4. Live Match Preview Summary
        self._summary_lbl = QLabel("请输入或粘贴鸟类名录以实时预览匹配结果")
        self._summary_lbl.setObjectName("MatchSummary")
        root.addWidget(self._summary_lbl)

        miss_row = QHBoxLayout()
        miss_row.setSpacing(8)
        self._missing_lbl = QLabel()
        self._missing_lbl.setObjectName("MissingBox")
        self._missing_lbl.setWordWrap(True)
        self._missing_lbl.setVisible(False)
        self._btn_copy_missing = QPushButton("复制缺失名单")
        self._btn_copy_missing.setVisible(False)
        self._btn_copy_missing.clicked.connect(self._copy_missing)
        miss_row.addWidget(self._missing_lbl, 1)
        miss_row.addWidget(self._btn_copy_missing)
        root.addLayout(miss_row)

        # 5. Options
        opt_row = QHBoxLayout()
        opt_row.setSpacing(16)
        self._chk_dedup = QCheckBox("自动去除重复鸟种（保留首次顺序）")
        self._chk_dedup.setChecked(True)
        self._chk_dedup.toggled.connect(self._update_match_preview)

        self._chk_keep_missing = QCheckBox("缺失模型的鸟种也保留空位铭牌")
        self._chk_keep_missing.setChecked(False)
        self._chk_keep_missing.toggled.connect(self._update_match_preview)
        opt_row.addWidget(self._chk_dedup)
        opt_row.addWidget(self._chk_keep_missing)
        opt_row.addStretch(1)
        root.addLayout(opt_row)

        # 6. Action Buttons
        btns = QHBoxLayout()
        btns.addStretch(1)
        btn_cancel = QPushButton("取消")
        btn_cancel.clicked.connect(self.reject)
        self._btn_gen = QPushButton("生成粘土收藏架")
        self._btn_gen.setObjectName("GenBtn")
        self._btn_gen.clicked.connect(self.accept)
        btns.addWidget(btn_cancel)
        btns.addWidget(self._btn_gen)
        root.addLayout(btns)

        self.refresh_library_banner()
        self._update_match_preview()

    def refresh_library_banner(self) -> None:
        if self._library.folder and self._library.files:
            self._lib_lbl.setText(
                f"当前模型库：<b>{self._library.folder}</b>（已索引 <b>{len(self._library.files)}</b> 个粘土模型）"
            )
        else:
            self._lib_lbl.setText(
                "<span style='color:#9A5B1F;'>尚未绑定本地粘土模型库</span>（可点击右侧选择你的 PNG/WebP 文件夹；未选择时仅可演示内置仓鸮模型）"
            )

    def _on_pick_library(self) -> None:
        self.choose_library_requested.emit()
        self.refresh_library_banner()
        self._update_match_preview()

    def _paste_from_clipboard(self) -> None:
        txt = QApplication.clipboard().text()
        if txt:
            self._editor.setPlainText(txt)

    def _fill_sample(self) -> None:
        if self._library.files:
            sample = [p.stem for p in self._library.files[:14]]
            self._editor.setPlainText("\n".join(f"{i + 1}. {name}" for i, name in enumerate(sample)))
        else:
            self._editor.setPlainText("1. 仓鸮\n2. 普通翠鸟\n3. 戴胜\n4. 北长尾山雀\n5. 红胁蓝尾鸲\n6. 仙八色鸫\n7. 栗喉蜂虎")

    def _copy_missing(self) -> None:
        if self._missing_names:
            QApplication.clipboard().setText("\n".join(self._missing_names))
            self._btn_copy_missing.setText("已复制 ✓")
            QTimer.singleShot(1500, lambda: self._btn_copy_missing.setText("复制缺失名单"))

    def _update_match_preview(self) -> None:
        names = parse_bird_checklist_text(self._editor.toPlainText(), deduplicate=self._chk_dedup.isChecked())
        self._matched = []
        self._missing_names = []

        if not names:
            self._summary_lbl.setText("请输入或粘贴鸟类名录以实时预览匹配结果")
            self._missing_lbl.setVisible(False)
            self._btn_copy_missing.setVisible(False)
            self._btn_gen.setEnabled(False)
            return

        has_lib = bool(self._library.files)
        for name in names:
            if has_lib:
                hit = self._library.match(name)
            else:
                # Built-in fallback demo mode: match "仓鸮" / "Barn Owl" to bundled owl PNG
                hit = DEFAULT_OWL_PATH if _norm_token(name) in ("仓鸮", "barnowl", "tytojavanica", "tytoalba") else None
            self._matched.append((name, hit))
            if hit is None:
                self._missing_names.append(name)

        matched_cnt = len(names) - len(self._missing_names)
        self._summary_lbl.setText(
            f"共识别 {len(names)} 种鸟  ·  匹配到粘土模型 {matched_cnt} 种  ·  暂无模型 {len(self._missing_names)} 种"
        )

        if self._missing_names:
            preview = "、".join(self._missing_names[:18])
            if len(self._missing_names) > 18:
                preview += f" 等共 {len(self._missing_names)} 种"
            self._missing_lbl.setText(f"未在模型库中找到：{preview}")
            self._missing_lbl.setVisible(True)
            self._btn_copy_missing.setVisible(True)
        else:
            self._missing_lbl.setVisible(False)
            self._btn_copy_missing.setVisible(False)

        can_gen = matched_cnt > 0 or (self._chk_keep_missing.isChecked() and len(names) > 0)
        self._btn_gen.setEnabled(can_gen)

    def result_payload(self) -> Tuple[str, List[Tuple[str, Optional[Path]]], bool]:
        return (
            self._editor.toPlainText(),
            list(self._matched),
            self._chk_keep_missing.isChecked(),
        )


class ClayInspectDialog(QDialog):
    """Museum-style close-up inspection dialog when clicking a bird on the shelf."""

    toggle_collect_requested = Signal(str)

    def __init__(
        self,
        species: ClaySpecies,
        sprite_cache: ClaySpriteCache,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.species = species
        self.setWindowTitle(f"粘土标本检视 · {species.cn_name}")
        self.setMinimumSize(460, 520)
        self.setStyleSheet(
            """
            QDialog { background-color: #F7F3EC; color: #2E261E; }
            QLabel#Title { font-size: 22px; font-weight: 700; color: #261E17; }
            QLabel#Sub { font-size: 13px; color: #7A6B5C; }
            QFrame#Stage {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 #EFE8DC, stop:0.82 #E6DDCE, stop:0.83 #D2AE82, stop:1 #BA8F5D);
                border: 1px solid #D9CBB6;
                border-radius: 14px;
            }
            QFrame#MetaCard {
                background-color: #FFFFFF;
                border: 1px solid #E6DDD0;
                border-radius: 10px;
            }
            QPushButton {
                background-color: #FFFFFF;
                border: 1px solid #D5C8B7;
                border-radius: 8px;
                padding: 8px 16px;
                font-size: 13px;
                font-weight: 600;
                color: #3B3026;
            }
            QPushButton:hover { background-color: #F2EBE0; }
            QPushButton#ActionBtn { background-color: #2F5D4B; color: #FFFFFF; border: none; }
            QPushButton#ActionBtn:hover { background-color: #264D3E; }
            QPushButton#RemoveBtn {
                background-color: #FFF4F2;
                color: #B44133;
                border: 1px solid #E8C0BA;
            }
            QPushButton#RemoveBtn:hover { background-color: #FCE6E2; }
            """
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(14)

        stage = QFrame()
        stage.setObjectName("Stage")
        stage.setMinimumHeight(290)
        stage_lay = QVBoxLayout(stage)
        stage_lay.setContentsMargins(16, 16, 16, 22)
        stage_lay.setAlignment(Qt.AlignmentFlag.AlignCenter)

        img_lbl = QLabel()
        img_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if species.image_path:
            res = sprite_cache.get_pixmap_async(
                species.image_path,
                target_phys_h=480,
                flip_x=species.flip_x,
                silhouette=not species.collected,
                sync_if_missing=True,
            )
            if res is not None:
                pix, _ = res
                scaled = pix.scaled(
                    QSize(260, 260),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                img_lbl.setPixmap(scaled)
        else:
            img_lbl.setText("暂无对应粘土模型文件")
            img_lbl.setStyleSheet("color: #8D7E6E; font-size: 14px;")
        stage_lay.addWidget(img_lbl)
        root.addWidget(stage)

        header = QVBoxLayout()
        header.setSpacing(2)
        title = QLabel(species.cn_name)
        title.setObjectName("Title")
        sub = QLabel(f"{species.en_name}  ·  {species.family}")
        sub.setObjectName("Sub")
        header.addWidget(title)
        header.addWidget(sub)
        root.addLayout(header)

        meta = QFrame()
        meta.setObjectName("MetaCard")
        meta_lay = QHBoxLayout(meta)
        meta_lay.setContentsMargins(14, 10, 14, 10)
        status_text = "已解锁 · 已上架" if species.collected else "暂无模型 / 未收集"
        meta_items = [
            ("展示状态", status_text),
            ("位置偏移", f"X:{species.offset_x * 100:+.1f}%  Y:{species.offset_y * 100:+.1f}%"),
            ("缩放比例", f"{int(round(species.custom_scale * 100))}%"),
        ]
        for k, v in meta_items:
            col = QVBoxLayout()
            col.setSpacing(2)
            lk = QLabel(k)
            lk.setStyleSheet("font-size: 11px; color: #8D7E6E;")
            lv = QLabel(v)
            lv.setStyleSheet("font-size: 13px; font-weight: 600; color: #2D241C;")
            col.addWidget(lk)
            col.addWidget(lv)
            meta_lay.addLayout(col)
        root.addWidget(meta)

        btns = QHBoxLayout()
        btns.setSpacing(10)
        if species.image_path:
            toggle_btn = QPushButton("从架子上移除" if species.collected else "重新上架")
            toggle_btn.setObjectName("RemoveBtn" if species.collected else "ActionBtn")
            toggle_btn.clicked.connect(self._on_toggle)
            btns.addWidget(toggle_btn)
        btns.addStretch(1)
        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(self.accept)
        btns.addWidget(close_btn)
        root.addLayout(btns)

    def _on_toggle(self) -> None:
        self.toggle_collect_requested.emit(self.species.species_id)
        self.accept()


class ExportShelfDialog(QDialog):
    """Export settings dialog for generating crisp gallery images of the clay shelf."""

    def __init__(self, total_rows: int, show_nameplates: bool, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("导出粘土收藏架图片")
        self.setMinimumWidth(420)
        self.setStyleSheet(
            """
            QDialog { background-color: #FAF7F2; color: #2E261E; }
            QLabel { font-size: 13px; color: #3D3227; }
            QLabel#Note { font-size: 11px; color: #7C6C5A; }
            QComboBox, QSpinBox {
                background-color: #FFFFFF;
                border: 1px solid #D5C8B7;
                border-radius: 6px;
                padding: 5px 8px;
                font-size: 13px;
                color: #2E261E;
            }
            QCheckBox { font-size: 13px; color: #3D3227; }
            QPushButton {
                background-color: #FFFFFF;
                border: 1px solid #D5C8B7;
                border-radius: 7px;
                padding: 7px 16px;
                font-size: 13px;
                font-weight: 600;
                color: #3B3026;
            }
            QPushButton:hover { background-color: #F2EBE0; }
            QPushButton#ExportBtn { background-color: #2E5F4D; color: #FFFFFF; border: none; }
            QPushButton#ExportBtn:hover { background-color: #244D3E; }
            """
        )

        self._total_rows = max(1, total_rows)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(14)

        form = QFormLayout()
        form.setSpacing(10)

        self.width_combo = QComboBox()
        self.width_combo.addItem("1600 px 宽（标准高清）", 1600)
        self.width_combo.addItem("2400 px 宽（超清推荐 · 小红书 / 壁纸）", 2400)
        self.width_combo.addItem("3200 px 宽（印刷级原画）", 3200)
        self.width_combo.setCurrentIndex(1)
        form.addRow("输出清晰度：", self.width_combo)

        self.fmt_combo = QComboBox()
        self.fmt_combo.addItem("PNG（无损画质）", "PNG")
        self.fmt_combo.addItem("JPEG（高质量 95%，体积小）", "JPG")
        self.fmt_combo.addItem("WebP（高清小体积）", "WEBP")
        form.addRow("图片格式：", self.fmt_combo)

        range_row = QHBoxLayout()
        range_row.setSpacing(6)
        self.start_spin = QSpinBox()
        self.start_spin.setRange(1, self._total_rows)
        self.start_spin.setValue(1)
        self.end_spin = QSpinBox()
        self.end_spin.setRange(1, self._total_rows)
        self.end_spin.setValue(min(self._total_rows, 10) if self._total_rows > 20 else self._total_rows)
        range_row.addWidget(QLabel("第"))
        range_row.addWidget(self.start_spin)
        range_row.addWidget(QLabel("层  至  第"))
        range_row.addWidget(self.end_spin)
        range_row.addWidget(QLabel(f"层（共 {self._total_rows} 层）"))
        range_row.addStretch(1)
        form.addRow("导出层范围：", range_row)

        self.chk_wall = QCheckBox("保留暖白展厅墙面边距与木柜投影")
        self.chk_wall.setChecked(True)
        form.addRow("", self.chk_wall)

        self.chk_plates = QCheckBox("包含木架前缘物种铭牌")
        self.chk_plates.setChecked(show_nameplates)
        form.addRow("", self.chk_plates)

        lay.addLayout(form)

        note = QLabel("导出时会自动隐藏对齐参考线与选中框，并同步加载所有导出层的高清粘土原图（绝不出现空位占位符）。")
        note.setObjectName("Note")
        note.setWordWrap(True)
        lay.addWidget(note)

        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(self.reject)
        ok_btn = QPushButton("选择保存位置并导出")
        ok_btn.setObjectName("ExportBtn")
        ok_btn.clicked.connect(self._validate_and_accept)
        btns.addWidget(cancel_btn)
        btns.addWidget(ok_btn)
        lay.addLayout(btns)

    def _validate_and_accept(self) -> None:
        if self.start_spin.value() > self.end_spin.value():
            self.start_spin.setValue(self.end_spin.value())
        self.accept()

    def export_options(self) -> Tuple[int, str, int, int, bool, bool]:
        return (
            int(self.width_combo.currentData()),
            str(self.fmt_combo.currentData()),
            self.start_spin.value() - 1,
            self.end_spin.value() - 1,
            self.chk_wall.isChecked(),
            self.chk_plates.isChecked(),
        )


def _render_webp_variant(
    path: str,
    target_size: int,
    square_canvas: bool = False,
) -> Optional[Image.Image]:
    """Trim transparent borders and resize cleanly to fit inside target_size x target_size."""
    sprite = _trim_and_analyze_image(path, max_h=max(512, target_size))
    if sprite is None:
        return None
    img = sprite.trimmed_rgba
    w, h = img.size
    if w <= 0 or h <= 0:
        return None

    scale = min(target_size / float(w), target_size / float(h))
    if scale < 1.0 or square_canvas:
        new_w = max(1, min(target_size, int(round(w * scale))))
        new_h = max(1, min(target_size, int(round(h * scale))))
        if (new_w, new_h) != (w, h):
            img = img.resize((new_w, new_h), Image.Resampling.LANCZOS)

    if square_canvas:
        canvas = Image.new("RGBA", (target_size, target_size), (0, 0, 0, 0))
        ox = (target_size - img.width) // 2
        oy = (target_size - img.height) // 2
        canvas.alpha_composite(img, (ox, oy))
        return canvas
    return img


class BatchWebpOptionsDialog(QDialog):
    """Configure output dimensions (64/128/256/512), canvas mode, and quality for batch WebP."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("批量优化 WebP 参数设置")
        self.setMinimumWidth(440)
        self.setStyleSheet(
            """
            QDialog { background-color: #FAF7F2; color: #2E261E; }
            QLabel { font-size: 13px; color: #3D3227; }
            QLabel#Note { font-size: 11px; color: #7C6C5A; }
            QComboBox {
                background-color: #FFFFFF;
                border: 1px solid #D5C8B7;
                border-radius: 6px;
                padding: 5px 10px;
                font-size: 13px;
                color: #2E261E;
            }
            QPushButton {
                background-color: #FFFFFF;
                border: 1px solid #D5C8B7;
                border-radius: 7px;
                padding: 7px 16px;
                font-size: 13px;
                font-weight: 600;
                color: #3B3026;
            }
            QPushButton:hover { background-color: #F2EBE0; }
            QPushButton#OkBtn { background-color: #2E5F4D; color: #FFFFFF; border: none; }
            QPushButton#OkBtn:hover { background-color: #244D3E; }
            """
        )

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(14)

        form = QFormLayout()
        form.setSpacing(10)

        self.size_combo = QComboBox()
        self.size_combo.addItem("64 × 64 px（极轻小图标 / 列表缩略图）", 64)
        self.size_combo.addItem("128 × 128 px（轻量图标 / 贴纸）", 128)
        self.size_combo.addItem("256 × 256 px（紧凑收藏架推荐）", 256)
        self.size_combo.addItem("512 × 512 px（高清展架 / 放大检视推荐）", 512)
        self.size_combo.setCurrentIndex(2)
        form.addRow("生成尺寸：", self.size_combo)

        self.canvas_combo = QComboBox()
        self.canvas_combo.addItem("自动裁边，等比缩放入框（长边 ≤ 目标尺寸）", False)
        self.canvas_combo.addItem("居中填充为固定正方形画布（精确 N × N 像素）", True)
        form.addRow("画布模式：", self.canvas_combo)

        self.quality_combo = QComboBox()
        self.quality_combo.addItem("88（推荐，画质与体积均衡）", (88, False))
        self.quality_combo.addItem("80（更小体积）", (80, False))
        self.quality_combo.addItem("95（高保真）", (95, False))
        self.quality_combo.addItem("无损压缩（Lossless）", (100, True))
        form.addRow("压缩质量：", self.quality_combo)

        lay.addLayout(form)

        note = QLabel(
            "说明：所有模式均保留透明背景，不会修改原图；若源目录已有 clay_offsets.json 微调记录，会自动同步复制到输出目录。"
        )
        note.setObjectName("Note")
        note.setWordWrap(True)
        lay.addWidget(note)

        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(self.reject)
        ok_btn = QPushButton("下一步：选择文件夹")
        ok_btn.setObjectName("OkBtn")
        ok_btn.clicked.connect(self.accept)
        btns.addWidget(cancel_btn)
        btns.addWidget(ok_btn)
        lay.addLayout(btns)

    def options(self) -> Tuple[int, bool, int, bool]:
        target_size = int(self.size_combo.currentData())
        square_canvas = bool(self.canvas_combo.currentData())
        quality, lossless = self.quality_combo.currentData()
        return target_size, square_canvas, int(quality), bool(lossless)


class ClayShelfCanvas(QWidget):
    """Virtualized modular infinite oak shelf with alignment-guide fine-tuning & HD export."""

    species_clicked = Signal(str)
    selection_changed = Signal(object)
    species_adjusted = Signal(object, bool)

    def __init__(
        self,
        shelf_renderer: ModularShelfRenderer,
        sprite_cache: ClaySpriteCache,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._shelf = shelf_renderer
        self._sprites = sprite_cache
        self._items: List[ClaySpecies] = []

        self._cols: int = 7
        self._show_uncollected_slots: bool = False
        self._show_nameplates: bool = True
        self._min_visible_rows: int = 3
        self._vary_sizes: bool = False

        # Edit / Fine-Tuning Mode state
        self._edit_mode: bool = False
        self._show_guides: bool = True
        self._selected_id: Optional[str] = None
        self._dragging: bool = False
        self._drag_mode: str = ""
        self._drag_handle: str = ""
        self._drag_species: Optional[ClaySpecies] = None
        self._drag_start_pos: QPointF = QPointF()
        self._drag_orig_ox: float = 0.0
        self._drag_orig_oy: float = 0.0
        self._drag_orig_scale: float = 1.0
        self._drag_anchor_pt: QPointF = QPointF()
        self._drag_start_dist: float = 1.0
        self._drag_slot_w: float = 120.0
        self._drag_cavity_h: float = 140.0
        self._selected_rect: Optional[QRectF] = None
        self._selected_slot_w: float = 120.0
        self._selected_cavity_h: float = 140.0
        self._hovered_handle: str = ""

        # Hover & drop-in animation states (0% idle CPU when inactive!)
        self._hovered_id: Optional[str] = None
        self._hover_progress: Dict[str, float] = {}
        self._drop_anim: Dict[str, float] = {}
        # Each hit entry: (actual_bird_rect, slot_rect, species, slot_w, cavity_h)
        self._slot_hits: List[Tuple[Optional[QRectF], QRectF, ClaySpecies, float, float]] = []

        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(16)
        self._anim_timer.timeout.connect(self._tick_animations)

        self._repaint_coalesce = QTimer(self)
        self._repaint_coalesce.setSingleShot(True)
        self._repaint_coalesce.setInterval(24)
        self._repaint_coalesce.timeout.connect(self.update)
        self._sprites.sprite_ready.connect(self._on_sprite_ready)

    def _on_sprite_ready(self, _path: str) -> None:
        if not self._repaint_coalesce.isActive():
            self._repaint_coalesce.start()

    def set_items(self, items: List[ClaySpecies], animate_new_ids: Optional[List[str]] = None) -> None:
        self._items = list(items)
        if self._selected_id is not None and not any(s.species_id == self._selected_id for s in self._items):
            self._selected_id = None
            self.selection_changed.emit(None)
        now = time.perf_counter()
        if animate_new_ids:
            for idx, sid in enumerate(animate_new_ids):
                self._drop_anim[sid] = now + idx * 0.04
            self._ensure_animating()
        self._update_canvas_height()
        self.update()

    def set_columns(self, cols: int) -> None:
        self._cols = max(3, min(12, cols))
        self._update_canvas_height()
        self.update()

    def set_show_uncollected_slots(self, enabled: bool) -> None:
        self._show_uncollected_slots = enabled
        self._update_canvas_height()
        self.update()

    def set_show_nameplates(self, enabled: bool) -> None:
        self._show_nameplates = enabled
        self.update()

    def set_vary_sizes(self, enabled: bool) -> None:
        self._vary_sizes = enabled
        self.update()

    def set_edit_mode(self, enabled: bool) -> None:
        self._edit_mode = enabled
        self._dragging = False
        self._drag_species = None
        if enabled:
            self._hover_progress.clear()
            items = self.displayed_items()
            if self._selected_id is None and items:
                self._selected_id = items[0].species_id
                self.selection_changed.emit(items[0])
            else:
                self.selection_changed.emit(self.selected_species())
            self.setFocus()
        else:
            self.selection_changed.emit(None)
        self.update()

    def set_show_guides(self, enabled: bool) -> None:
        self._show_guides = enabled
        self.update()

    def selected_species(self) -> Optional[ClaySpecies]:
        if self._selected_id is None:
            return None
        return next((s for s in self.displayed_items() if s.species_id == self._selected_id), None)

    def displayed_items(self) -> List[ClaySpecies]:
        if self._show_uncollected_slots:
            return self._items
        return [s for s in self._items if s.collected]

    def row_count(self) -> int:
        n = len(self.displayed_items())
        needed = math.ceil(n / max(1, self._cols)) if n > 0 else 1
        return max(self._min_visible_rows, needed)

    def compute_layout_metrics(
        self,
        total_w: int,
        include_wall_margin: bool = True,
    ) -> Tuple[int, int, int, int, int]:
        avail_w = max(560, total_w)
        if include_wall_margin:
            side_pad = max(24, min(110, int(avail_w * 0.048)))
            cabinet_w = max(500, avail_w - side_pad * 2)
            cabinet_x = (avail_w - cabinet_w) // 2
            top_margin = max(26, int(round(side_pad * 0.72)))
        else:
            cabinet_x = 0
            cabinet_w = avail_w
            top_margin = 0

        approx_inner_w = cabinet_w * 0.92
        slot_w = approx_inner_w / max(1, self._cols)
        cavity_h = max(108.0, slot_w * 1.18)
        if total_w <= 1600:
            cavity_h = min(228.0, cavity_h)
        repeat_row_h = int(round(cavity_h / (397.0 / float(SHELF_REPEAT_H))))
        top_plank_h = int(round(repeat_row_h * (SHELF_TOP_PLANK_H / float(SHELF_REPEAT_H))))
        top_row_h = repeat_row_h + top_plank_h
        return cabinet_x, cabinet_w, top_margin, top_row_h, repeat_row_h

    def _update_canvas_height(self) -> None:
        _, _, top_margin, top_row_h, repeat_row_h = self.compute_layout_metrics(self.width(), True)
        rows = self.row_count()
        total_h = top_margin + top_row_h + max(0, rows - 1) * repeat_row_h + 44
        if self.minimumHeight() != total_h:
            self.setMinimumHeight(total_h)
            self.resize(self.width(), total_h)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_canvas_height()

    def _ensure_animating(self) -> None:
        if not self._anim_timer.isActive():
            self._anim_timer.start()

    def _tick_animations(self) -> None:
        now = time.perf_counter()
        still_active = False

        if not self._edit_mode:
            for sid in list(self._hover_progress.keys()):
                target = 1.0 if sid == self._hovered_id else 0.0
                cur = self._hover_progress[sid]
                nxt = cur + (target - cur) * 0.24
                if abs(target - nxt) < 0.01:
                    if target == 0.0:
                        del self._hover_progress[sid]
                    else:
                        self._hover_progress[sid] = 1.0
                else:
                    self._hover_progress[sid] = nxt
                    still_active = True

            if self._hovered_id is not None and self._hovered_id not in self._hover_progress:
                self._hover_progress[self._hovered_id] = 0.05
                still_active = True

        for sid in list(self._drop_anim.keys()):
            elapsed = now - self._drop_anim[sid]
            if elapsed >= 0.46:
                del self._drop_anim[sid]
            else:
                still_active = True

        self.update()
        if not still_active:
            self._anim_timer.stop()

    def _hit_test_full(self, pos: QPointF) -> Optional[Tuple[ClaySpecies, float, float]]:
        # Pass 1: check actual drawn figurine rects first (reverse order so top-most wins),
        # so scaled or offset models remain 100% draggable even outside their original slot!
        for draw_rect, _slot_rect, sp, sw, ch in reversed(self._slot_hits):
            if draw_rect is not None and draw_rect.contains(pos):
                return sp, sw, ch
        # Pass 2: fallback to slot rects (for placeholders or clicking nameplate area)
        for _draw_rect, slot_rect, sp, sw, ch in reversed(self._slot_hits):
            if slot_rect.contains(pos):
                return sp, sw, ch
        return None

    def _corner_handles(self, rect: QRectF) -> Dict[str, QPointF]:
        # Place handles slightly outward so small scaled-down birds keep a spacious inner drag body!
        outer = rect.adjusted(-4.0, -4.0, 4.0, 4.0)
        return {
            "tl": outer.topLeft(),
            "tr": outer.topRight(),
            "bl": outer.bottomLeft(),
            "br": outer.bottomRight(),
        }

    def _hit_test_handle(self, pos: QPointF) -> str:
        if not self._edit_mode or self._selected_rect is None:
            return ""
        # Adaptive corner hit radius so shrinking a bird never lets corner dots swallow the whole body!
        min_dim = min(self._selected_rect.width(), self._selected_rect.height())
        hit_r = max(5.5, min(9.5, min_dim * 0.22))
        best_name = ""
        best_dist = hit_r
        for name, pt in self._corner_handles(self._selected_rect).items():
            d = math.hypot(pos.x() - pt.x(), pos.y() - pt.y())
            if d <= best_dist:
                best_dist = d
                best_name = name
        return best_name

    def mouseMoveEvent(self, event) -> None:
        pos = event.position()
        if self._edit_mode and self._dragging and self._drag_species is not None:
            if self._drag_mode == "scale":
                cur_dist = max(12.0, math.hypot(pos.x() - self._drag_anchor_pt.x(), pos.y() - self._drag_anchor_pt.y()))
                ratio = cur_dist / max(12.0, self._drag_start_dist)
                new_scale = max(0.35, min(2.00, self._drag_orig_scale * ratio))
                self._drag_species.custom_scale = round(new_scale, 3)
                self.species_adjusted.emit(self._drag_species, False)
                self.update()
                return

            delta = pos - self._drag_start_pos
            dx_px = delta.x()
            dy_px = delta.y()
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                if abs(dx_px) >= abs(dy_px):
                    dy_px = 0.0
                else:
                    dx_px = 0.0
            new_ox = max(-0.80, min(0.80, self._drag_orig_ox + dx_px / max(20.0, self._drag_slot_w)))
            new_oy = max(-0.50, min(0.50, self._drag_orig_oy + dy_px / max(20.0, self._drag_cavity_h)))
            self._drag_species.offset_x = round(new_ox, 4)
            self._drag_species.offset_y = round(new_oy, 4)
            self.species_adjusted.emit(self._drag_species, False)
            self.update()
            return

        if self._edit_mode:
            handle = self._hit_test_handle(pos)
            if handle != self._hovered_handle:
                self._hovered_handle = handle
                self.update()
            if handle in ("tl", "br"):
                self.setCursor(QCursor(Qt.CursorShape.SizeFDiagCursor))
                return
            if handle in ("tr", "bl"):
                self.setCursor(QCursor(Qt.CursorShape.SizeBDiagCursor))
                return
            # Hovering inside the currently selected figurine's body always shows move hand!
            if self._selected_rect is not None and self._selected_rect.contains(pos):
                self.setCursor(QCursor(Qt.CursorShape.OpenHandCursor))
                return

        hit = self._hit_test_full(pos)
        new_id = hit[0].species_id if hit is not None else None
        if new_id != self._hovered_id:
            self._hovered_id = new_id
            if not self._edit_mode and new_id is not None and new_id not in self._hover_progress:
                self._hover_progress[new_id] = 0.01
                self._ensure_animating()
            self.update()

        if self._edit_mode:
            self.setCursor(
                QCursor(Qt.CursorShape.OpenHandCursor)
                if new_id is not None
                else QCursor(Qt.CursorShape.ArrowCursor)
            )
        else:
            self.setCursor(
                QCursor(Qt.CursorShape.PointingHandCursor)
                if new_id is not None
                else QCursor(Qt.CursorShape.ArrowCursor)
            )
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        if self._hovered_id is not None or self._hovered_handle:
            self._hovered_id = None
            self._hovered_handle = ""
            self.setCursor(QCursor(Qt.CursorShape.ArrowCursor))
            if not self._edit_mode:
                self._ensure_animating()
            self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position()
            if self._edit_mode:
                self.setFocus()
                sel_sp = self.selected_species()
                # 1. Check outward corner scale handles first
                handle = self._hit_test_handle(pos)
                if handle and sel_sp is not None and self._selected_rect is not None:
                    self._dragging = True
                    self._drag_mode = "scale"
                    self._drag_handle = handle
                    self._drag_species = sel_sp
                    self._drag_orig_scale = sel_sp.custom_scale
                    self._drag_anchor_pt = QPointF(self._selected_rect.center().x(), self._selected_rect.bottom())
                    self._drag_start_dist = max(
                        12.0,
                        math.hypot(pos.x() - self._drag_anchor_pt.x(), pos.y() - self._drag_anchor_pt.y()),
                    )
                    return

                # 2. Priority check: clicking anywhere inside the currently selected bird's drawn body
                #    ALWAYS drags that selected bird (even if scaled very large/small or moved across shelves!)
                if sel_sp is not None and self._selected_rect is not None and self._selected_rect.contains(pos):
                    self._dragging = True
                    self._drag_mode = "move"
                    self._drag_handle = ""
                    self._drag_species = sel_sp
                    self._drag_start_pos = pos
                    self._drag_orig_ox = sel_sp.offset_x
                    self._drag_orig_oy = sel_sp.offset_y
                    self._drag_slot_w = self._selected_slot_w
                    self._drag_cavity_h = self._selected_cavity_h
                    self.setCursor(QCursor(Qt.CursorShape.ClosedHandCursor))
                    self.update()
                    return

                # 3. Otherwise select and drag whichever bird was clicked
                hit = self._hit_test_full(pos)
                if hit is not None:
                    sp, sw, ch = hit
                    self._selected_id = sp.species_id
                    self._dragging = True
                    self._drag_mode = "move"
                    self._drag_handle = ""
                    self._drag_species = sp
                    self._drag_start_pos = pos
                    self._drag_orig_ox = sp.offset_x
                    self._drag_orig_oy = sp.offset_y
                    self._drag_slot_w = sw
                    self._drag_cavity_h = ch
                    self.setCursor(QCursor(Qt.CursorShape.ClosedHandCursor))
                    self.selection_changed.emit(sp)
                    self.update()
                return
            else:
                hit = self._hit_test_full(pos)
                if hit is not None:
                    self.species_clicked.emit(hit[0].species_id)
                    return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._dragging:
            sp = self._drag_species
            self._dragging = False
            self._drag_mode = ""
            self._drag_handle = ""
            self._drag_species = None
            self.setCursor(QCursor(Qt.CursorShape.OpenHandCursor))
            if sp is not None:
                self.species_adjusted.emit(sp, True)
            self.update()
            return
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event) -> None:
        if self._edit_mode and (event.modifiers() & Qt.KeyboardModifier.ControlModifier):
            sp = self.selected_species()
            if sp is not None:
                step = 0.02 if event.angleDelta().y() > 0 else -0.02
                sp.custom_scale = round(max(0.35, min(2.00, sp.custom_scale + step)), 3)
                self.species_adjusted.emit(sp, True)
                self.update()
                event.accept()
                return
        super().wheelEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if not self._edit_mode:
            super().keyPressEvent(event)
            return
        sp = self.selected_species()
        if sp is None:
            super().keyPressEvent(event)
            return

        key = event.key()
        step = 0.02 if (event.modifiers() & Qt.KeyboardModifier.ShiftModifier) else 0.005
        changed = False
        if key == Qt.Key.Key_Left:
            sp.offset_x = round(max(-0.80, sp.offset_x - step), 4)
            changed = True
        elif key == Qt.Key.Key_Right:
            sp.offset_x = round(min(0.80, sp.offset_x + step), 4)
            changed = True
        elif key == Qt.Key.Key_Up:
            sp.offset_y = round(max(-0.50, sp.offset_y - step), 4)
            changed = True
        elif key == Qt.Key.Key_Down:
            sp.offset_y = round(min(0.50, sp.offset_y + step), 4)
            changed = True
        elif key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal, Qt.Key.Key_BracketRight):
            sp.custom_scale = round(min(2.00, sp.custom_scale + 0.02), 3)
            changed = True
        elif key in (Qt.Key.Key_Minus, Qt.Key.Key_BracketLeft):
            sp.custom_scale = round(max(0.35, sp.custom_scale - 0.02), 3)
            changed = True
        elif key in (Qt.Key.Key_R, Qt.Key.Key_0):
            sp.offset_x = 0.0
            sp.offset_y = 0.0
            sp.custom_scale = 1.0
            changed = True

        if changed:
            self.species_adjusted.emit(sp, True)
            self.update()
            event.accept()
            return
        super().keyPressEvent(event)

    def _render_scene(
        self,
        p: QPainter,
        canvas_w: int,
        canvas_h: int,
        start_row: int,
        end_row: int,
        dpr: float,
        *,
        for_export: bool = False,
        include_wall_margin: bool = True,
        show_nameplates: bool = True,
        progress_cb=None,
    ) -> None:
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        cab_x, cab_w, top_margin, top_row_h, repeat_row_h = self.compute_layout_metrics(
            canvas_w, include_wall_margin=include_wall_margin
        )
        items = self.displayed_items()
        num_rows_drawn = end_row - start_row + 1

        if include_wall_margin:
            wall_grad = QLinearGradient(0, 0, canvas_w, canvas_h)
            wall_grad.setColorAt(0.0, QColor("#EFEAE0"))
            wall_grad.setColorAt(0.45, QColor("#E9E2D6"))
            wall_grad.setColorAt(1.0, QColor("#DFD7C9"))
            p.fillRect(QRectF(0, 0, canvas_w, canvas_h), wall_grad)
        else:
            p.fillRect(QRectF(0, 0, canvas_w, canvas_h), QColor("#C69E6F"))

        if for_export:
            total_cab_h = top_row_h + max(0, num_rows_drawn - 1) * repeat_row_h
        else:
            all_rows = self.row_count()
            total_cab_h = top_row_h + max(0, all_rows - 1) * repeat_row_h

        if include_wall_margin:
            shadow_rect = QRectF(cab_x + 4, top_margin + 8, cab_w, total_cab_h)
            scale_sh = max(1.0, canvas_w / 1240.0)
            for spread, alpha in ((16, 10), (9, 18), (4, 30)):
                sp_px = spread * scale_sh
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(54, 40, 24, alpha))
                p.drawRoundedRect(shadow_rect.adjusted(-sp_px, -sp_px * 0.4, sp_px, sp_px), 4, 4)

        if not for_export:
            self._slot_hits.clear()
            self._selected_rect = None

        hovered_tooltip_data: Optional[Tuple[QRectF, ClaySpecies]] = None
        selected_overlay: Optional[Tuple[QRectF, ClaySpecies, float, float, float, float, float]] = None
        now = time.perf_counter()

        # Precompute geometry for all rows to support clean 4-pass layered rendering!
        # Layered order guarantees birds moved past the bottom edge of a shelf are NEVER occluded
        # by the opaque oak wood frame of the shelf row underneath!
        row_geos: List[dict] = []
        for rel_idx, row_idx in enumerate(range(start_row, end_row + 1)):
            is_top = (rel_idx == 0) if for_export else (row_idx == 0)
            row_h = top_row_h if is_top else repeat_row_h
            if for_export:
                row_y = top_margin if rel_idx == 0 else (top_margin + top_row_h + (rel_idx - 1) * repeat_row_h)
            else:
                row_y = top_margin if row_idx == 0 else (top_margin + top_row_h + (row_idx - 1) * repeat_row_h)

            src_y0 = 0 if is_top else SHELF_REPEAT_START_Y
            src_h = SHELF_SRC_H if is_top else SHELF_REPEAT_H
            scale_y = row_h / float(src_h)

            inner_left = cab_x + SHELF_INNER_LEFT_X * scale_y
            inner_right = cab_x + cab_w - (SHELF_SRC_W - SHELF_INNER_RIGHT_X) * scale_y
            inner_w = max(60.0, inner_right - inner_left)

            cavity_top = row_y + (SHELF_INNER_TOP_Y - src_y0) * scale_y
            shelf_stand_y = row_y + (SHELF_LEDGER_STAND_Y - src_y0) * scale_y
            front_plank_y = row_y + (SHELF_SURFACE_FRONT_Y - src_y0) * scale_y
            front_plank_h = max(10.0, (SHELF_SRC_H - SHELF_SURFACE_FRONT_Y) * scale_y)
            cavity_h = max(40.0, shelf_stand_y - cavity_top)
            slot_w = inner_w / float(self._cols)
            row_geos.append(
                {
                    "rel_idx": rel_idx,
                    "row_idx": row_idx,
                    "is_top": is_top,
                    "row_h": row_h,
                    "row_y": row_y,
                    "inner_left": inner_left,
                    "inner_right": inner_right,
                    "inner_w": inner_w,
                    "cavity_top": cavity_top,
                    "shelf_stand_y": shelf_stand_y,
                    "front_plank_y": front_plank_y,
                    "front_plank_h": front_plank_h,
                    "cavity_h": cavity_h,
                    "slot_w": slot_w,
                    "ref_top_y": shelf_stand_y - cavity_h * 0.81,
                }
            )

        # ---- PASS 1: Complete Modular Oak Cabinet Background + Background Guides ----
        for g in row_geos:
            row_pix = self._shelf.get_row_pixmap(cab_w, g["row_h"], is_top_row=g["is_top"])
            p.drawPixmap(cab_x, g["row_y"], row_pix)

            if not for_export and self._edit_mode and self._show_guides:
                p.save()
                pen_top = QPen(QColor(46, 134, 114, 110), 1.0, Qt.PenStyle.DashLine)
                p.setPen(pen_top)
                p.drawLine(QPointF(g["inner_left"], g["ref_top_y"]), QPointF(g["inner_right"], g["ref_top_y"]))

                pen_v = QPen(QColor(46, 134, 114, 85), 1.0, Qt.PenStyle.DotLine)
                p.setPen(pen_v)
                for col_i in range(self._cols):
                    cx = g["inner_left"] + (col_i + 0.5) * g["slot_w"]
                    p.drawLine(QPointF(cx, g["cavity_top"] + 4), QPointF(cx, g["front_plank_y"] - 2))
                p.restore()

            if len(items) == 0 and g["row_idx"] == 0 and not for_export:
                p.setPen(QColor(135, 118, 98, 175))
                p.setFont(QFont("Microsoft YaHei UI", 12))
                p.drawText(
                    QRectF(g["inner_left"], g["cavity_top"], g["inner_w"], g["cavity_h"]),
                    Qt.AlignmentFlag.AlignCenter,
                    "木架已就绪 · 点击上方「设置模型库」并「按名录生成」，粘贴鸟名即可一键摆上架子",
                )

        # ---- PASS 2: Mounted Nameplates on Front Oak Planks ----
        if show_nameplates and len(items) > 0:
            for g in row_geos:
                row_idx = g["row_idx"]
                start_i = row_idx * self._cols
                end_i = min(len(items), start_i + self._cols)
                slot_w = g["slot_w"]
                front_plank_y = g["front_plank_y"]
                front_plank_h = g["front_plank_h"]
                for slot_col, item_idx in enumerate(range(start_i, end_i)):
                    sp = items[item_idx]
                    slot_cx = g["inner_left"] + (slot_col + 0.5) * slot_w
                    h_prog = 0.0 if (for_export or self._edit_mode) else self._hover_progress.get(sp.species_id, 0.0)

                    plate_font_size = max(8, int(round(front_plank_h * 0.50)))
                    f_plate = QFont("Microsoft YaHei UI", plate_font_size)
                    f_plate.setWeight(QFont.Weight.DemiBold)
                    fm = QFontMetrics(f_plate)
                    label_text = sp.cn_name if (sp.collected and sp.image_path) else f"? {sp.cn_name}"
                    text_w = fm.horizontalAdvance(label_text)
                    pill_w = min(slot_w * 0.88, text_w + max(14, int(front_plank_h * 0.65)))
                    pill_h = min(front_plank_h * 0.78, fm.height() + max(3, int(front_plank_h * 0.14)))
                    pill_rect = QRectF(
                        slot_cx - pill_w * 0.5,
                        front_plank_y + (front_plank_h - pill_h) * 0.5,
                        pill_w,
                        pill_h,
                    )
                    p.save()
                    if sp.collected and sp.image_path:
                        is_sel_edit = (not for_export and self._edit_mode and sp.species_id == self._selected_id)
                        bg_alpha = int(200 + 40 * h_prog)
                        p.setBrush(QColor(232, 248, 243, 245) if is_sel_edit else QColor(251, 246, 236, bg_alpha))
                        p.setPen(
                            QPen(QColor("#1A8A6F"), 1.3)
                            if is_sel_edit
                            else QPen(QColor(152, 118, 76, int(140 + 80 * h_prog)), 0.9)
                        )
                        txt_color = QColor("#155444") if is_sel_edit else QColor("#3A2B1C")
                    else:
                        p.setBrush(QColor(242, 234, 222, 130))
                        p.setPen(QPen(QColor(150, 128, 102, 95), 0.8))
                        txt_color = QColor(115, 96, 76, 175)
                    p.drawRoundedRect(pill_rect, max(3.0, front_plank_h * 0.14), max(3.0, front_plank_h * 0.14))
                    p.setFont(f_plate)
                    p.setPen(txt_color)
                    elided = fm.elidedText(label_text, Qt.TextElideMode.ElideRight, int(pill_w - 8))
                    p.drawText(pill_rect, Qt.AlignmentFlag.AlignCenter, elided)
                    p.restore()

        # ---- PASS 3: Clay Bird Figurines & Pedestal Shadows (Rendered OVER Complete Cabinet!) ----
        # Defer the currently selected bird in Edit Mode so it always paints on top while dragging/scaling!
        deferred_selected_draw = None

        def _draw_bird_entry(entry: dict) -> Optional[QRectF]:
            sp: ClaySpecies = entry["sp"]
            g: dict = entry["g"]
            slot_x: float = entry["slot_x"]
            slot_cx: float = entry["slot_cx"]
            slot_w: float = g["slot_w"]
            cavity_top: float = g["cavity_top"]
            cavity_h: float = g["cavity_h"]
            shelf_stand_y: float = g["shelf_stand_y"]
            front_plank_y: float = g["front_plank_y"]
            front_plank_h: float = g["front_plank_h"]
            row_h: int = g["row_h"]

            h_prog = 0.0 if (for_export or self._edit_mode) else self._hover_progress.get(sp.species_id, 0.0)
            drop_y_off = 0.0
            drop_alpha = 1.0
            drop_scale = 1.0
            if not for_export and sp.species_id in self._drop_anim:
                t = (now - self._drop_anim[sp.species_id]) / 0.42
                if t < 0.0:
                    drop_alpha = 0.0
                elif t < 1.0:
                    ease = 1.0 - (1.0 - t) ** 3
                    bounce = math.sin(t * math.pi * 2.2) * (1.0 - t) * 4.5
                    drop_y_off = -(1.0 - ease) * 34.0 + bounce
                    drop_alpha = min(1.0, t * 2.4)
                    drop_scale = 0.92 + 0.08 * ease

            if drop_alpha <= 0.01:
                return None

            size_factor = (sp.size_scale if self._vary_sizes else 0.93) * sp.custom_scale
            max_bird_h = cavity_h * 0.87 * size_factor
            max_bird_w = slot_w * 0.90 * sp.custom_scale

            res = (
                self._sprites.get_pixmap_async(
                    sp.image_path,
                    target_phys_h=int(round(max_bird_h * dpr * 1.15)),
                    flip_x=sp.flip_x,
                    silhouette=not sp.collected,
                    sync_if_missing=for_export,
                )
                if sp.image_path
                else None
            )

            slot_hit_rect = QRectF(
                slot_x + 4,
                cavity_top + 4,
                slot_w - 8,
                (front_plank_y + front_plank_h) - cavity_top - 4,
            )

            if res is None:
                if not for_export:
                    self._slot_hits.append((None, slot_hit_rect, sp, slot_w, cavity_h))
                if not sp.image_path:
                    ring_w = min(slot_w * 0.48, 56.0)
                    ring_rect = QRectF(slot_cx - ring_w * 0.5, shelf_stand_y - 4.0, ring_w, 8.0)
                    p.save()
                    p.setPen(QPen(QColor(150, 122, 88, 130), 1.2, Qt.PenStyle.DashLine))
                    p.setBrush(QColor(170, 145, 112, 26))
                    p.drawEllipse(ring_rect)
                    p.setPen(QColor(145, 126, 102, 165))
                    p.setFont(QFont("Microsoft YaHei UI", max(8, int(front_plank_h * 0.42))))
                    p.drawText(
                        QRectF(slot_x + 4, cavity_top + 10, slot_w - 8, cavity_h - 24),
                        Qt.AlignmentFlag.AlignCenter,
                        "待补模型",
                    )
                    p.restore()
                else:
                    ph_w = min(slot_w * 0.44, 52.0)
                    p.save()
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(QColor(150, 128, 102, 48))
                    p.drawEllipse(QRectF(slot_cx - ph_w * 0.5, shelf_stand_y - 3.5, ph_w, 7.0))
                    p.restore()
                return None

            pix, sprite = res
            draw_h = max_bird_h
            draw_w = draw_h * sprite.aspect_ratio
            if draw_w > max_bird_w:
                draw_w = max_bird_w
                draw_h = draw_w / max(0.1, sprite.aspect_ratio)

            hover_scale = 1.0 + 0.045 * h_prog
            hover_lift = 4.5 * h_prog
            final_w = draw_w * hover_scale * drop_scale
            final_h = draw_h * hover_scale * drop_scale

            ped_c = (1.0 - sprite.base_center_ratio) if sp.flip_x else sprite.base_center_ratio
            anchor_ratio = 0.5 * 0.55 + ped_c * 0.45

            user_dx = sp.offset_x * slot_w
            user_dy = sp.offset_y * cavity_h

            draw_x = slot_cx - final_w * anchor_ratio + user_dx
            draw_y = shelf_stand_y - final_h - hover_lift + drop_y_off + user_dy

            p.save()
            p.setOpacity(drop_alpha)

            if sp.collected:
                if sp.flip_x:
                    bx0_r = 1.0 - sprite.base_x1_ratio
                    bx1_r = 1.0 - sprite.base_x0_ratio
                else:
                    bx0_r = sprite.base_x0_ratio
                    bx1_r = sprite.base_x1_ratio
                base_left = draw_x + final_w * bx0_r
                base_w = max(14.0, final_w * (bx1_r - bx0_r))
                base_cx = base_left + base_w * 0.5

                lift_atten = max(0.35, 1.0 - (hover_lift + max(0.0, -drop_y_off)) / 36.0)
                shadow_y = draw_y + final_h + hover_lift - 1.5
                ao_h = max(5.0, 6.8 * (row_h / 185.0))
                cast_rect = QRectF(
                    base_cx - base_w * 0.56 + 2.5,
                    shadow_y - ao_h * 0.52,
                    base_w * 1.14,
                    ao_h * 1.15,
                )
                cast_grad = QRadialGradient(cast_rect.center(), cast_rect.width() * 0.54)
                cast_grad.setColorAt(0.0, QColor(36, 22, 10, int(72 * lift_atten)))
                cast_grad.setColorAt(0.70, QColor(42, 26, 12, int(28 * lift_atten)))
                cast_grad.setColorAt(1.0, QColor(42, 26, 12, 0))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(cast_grad))
                p.drawEllipse(cast_rect)

                ao_rect = QRectF(
                    base_cx - base_w * 0.51,
                    shadow_y - ao_h * 0.42,
                    base_w * 1.02,
                    ao_h * 0.72,
                )
                ao_grad = QRadialGradient(ao_rect.center(), ao_rect.width() * 0.52)
                ao_grad.setColorAt(0.0, QColor(28, 16, 6, int(148 * lift_atten)))
                ao_grad.setColorAt(0.75, QColor(38, 22, 10, int(68 * lift_atten)))
                ao_grad.setColorAt(1.0, QColor(38, 22, 10, 0))
                p.setBrush(QBrush(ao_grad))
                p.drawEllipse(ao_rect)
            else:
                ring_w = min(slot_w * 0.48, 56.0)
                ring_rect = QRectF(slot_cx - ring_w * 0.5, shelf_stand_y - 4.0, ring_w, 8.0)
                pen = QPen(QColor(135, 112, 84, 115), 1.2, Qt.PenStyle.DashLine)
                p.setPen(pen)
                p.setBrush(QColor(160, 136, 104, 24))
                p.drawEllipse(ring_rect)

            target_rect = QRectF(draw_x, draw_y, final_w, final_h)
            p.drawPixmap(target_rect, pix, QRectF(pix.rect()))
            p.restore()

            if not for_export:
                self._slot_hits.append((target_rect, slot_hit_rect, sp, slot_w, cavity_h))
            return target_rect

        if len(items) > 0:
            for g in row_geos:
                if progress_cb is not None:
                    if not progress_cb(g["rel_idx"], num_rows_drawn):
                        return
                row_idx = g["row_idx"]
                start_i = row_idx * self._cols
                end_i = min(len(items), start_i + self._cols)
                for slot_col, item_idx in enumerate(range(start_i, end_i)):
                    sp = items[item_idx]
                    slot_x = g["inner_left"] + slot_col * g["slot_w"]
                    slot_cx = slot_x + g["slot_w"] * 0.5
                    entry = {"sp": sp, "g": g, "slot_x": slot_x, "slot_cx": slot_cx}
                    if not for_export and self._edit_mode and sp.species_id == self._selected_id:
                        deferred_selected_draw = entry
                        continue
                    t_rect = _draw_bird_entry(entry)
                    if t_rect is not None and not for_export and not self._edit_mode and sp.species_id == self._hovered_id:
                        hovered_tooltip_data = (t_rect, sp)

            if deferred_selected_draw is not None:
                sel_rect = _draw_bird_entry(deferred_selected_draw)
                if sel_rect is not None:
                    g = deferred_selected_draw["g"]
                    sp = deferred_selected_draw["sp"]
                    selected_overlay = (
                        sel_rect,
                        sp,
                        g["shelf_stand_y"],
                        g["inner_left"],
                        g["inner_right"],
                        g["cavity_top"],
                        g["slot_w"],
                    )
                    self._selected_slot_w = g["slot_w"]
                    self._selected_cavity_h = g["cavity_h"]

        # ---- PASS 4: Foreground Baseline Guides, Selected Handle Frame, or Hover Card ----
        if not for_export and self._edit_mode and self._show_guides:
            for g in row_geos:
                p.save()
                pen_base = QPen(QColor(22, 148, 120, 210), 1.3, Qt.PenStyle.DashLine)
                p.setPen(pen_base)
                p.drawLine(
                    QPointF(g["inner_left"], g["shelf_stand_y"]),
                    QPointF(g["inner_right"], g["shelf_stand_y"]),
                )

                tag_rect = QRectF(g["inner_left"] + 4, g["shelf_stand_y"] - 16, 54, 14)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(22, 138, 112, 190))
                p.drawRoundedRect(tag_rect, 3, 3)
                p.setPen(QColor("#FFFFFF"))
                p.setFont(QFont("Microsoft YaHei UI", 7, QFont.Weight.Bold))
                p.drawText(tag_rect, Qt.AlignmentFlag.AlignCenter, "基准齐平线")
                p.restore()

        if selected_overlay is not None:
            sel_rect, sel_sp, _base_y, inner_left, inner_right, cavity_top, _sw = selected_overlay
            self._selected_rect = QRectF(sel_rect)
            p.save()
            p.setPen(QPen(QColor("#178B70"), 1.6, Qt.PenStyle.DashLine))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(sel_rect)

            p.setPen(QPen(QColor("#D95338"), 2.0))
            p.drawLine(
                QPointF(sel_rect.left() - 6, sel_rect.bottom()),
                QPointF(sel_rect.right() + 6, sel_rect.bottom()),
            )

            for h_name, h_pt in self._corner_handles(sel_rect).items():
                is_hot = (h_name == self._hovered_handle) or (
                    self._dragging and self._drag_mode == "scale" and self._drag_handle == h_name
                )
                r = 5.8 if is_hot else 4.6
                p.setPen(QPen(QColor("#147861"), 1.7))
                p.setBrush(QColor("#1A9B7E") if is_hot else QColor("#FFFFFF"))
                p.drawEllipse(h_pt, r, r)

            readout = (
                f"X:{sel_sp.offset_x * 100:+.1f}%  "
                f"Y:{sel_sp.offset_y * 100:+.1f}%  "
                f"缩放:{int(round(sel_sp.custom_scale * 100))}%"
            )
            f_rd = QFont("Microsoft YaHei UI", 8, QFont.Weight.DemiBold)
            fm_r = QFontMetrics(f_rd)
            rw = fm_r.horizontalAdvance(readout) + 14
            rh = 18
            rx = max(inner_left + 2, min(inner_right - rw - 2, sel_rect.center().x() - rw * 0.5))
            ry = max(8.0, sel_rect.top() - rh - 10)
            rd_rect = QRectF(rx, ry, rw, rh)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(24, 92, 76, 232))
            p.drawRoundedRect(rd_rect, 4, 4)
            p.setFont(f_rd)
            p.setPen(QColor("#FFFFFF"))
            p.drawText(rd_rect, Qt.AlignmentFlag.AlignCenter, readout)
            p.restore()

        if not for_export and hovered_tooltip_data is not None:
            self._paint_hover_card(p, hovered_tooltip_data[0], hovered_tooltip_data[1])

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        _, _, top_margin, top_row_h, repeat_row_h = self.compute_layout_metrics(self.width(), True)
        rows = self.row_count()

        vis_rect = event.rect()
        vis_top = vis_rect.top() - repeat_row_h
        vis_bot = vis_rect.bottom() + repeat_row_h

        if vis_top <= top_margin + top_row_h:
            first_row = 0
        else:
            first_row = max(1, 1 + int((vis_top - (top_margin + top_row_h)) // repeat_row_h))
        if vis_bot <= top_margin + top_row_h:
            last_row = 0
        else:
            last_row = min(rows - 1, 1 + int((vis_bot - (top_margin + top_row_h)) // repeat_row_h))

        self._render_scene(
            p,
            self.width(),
            self.height(),
            first_row,
            last_row,
            max(1.0, float(self.devicePixelRatioF())),
            for_export=False,
            include_wall_margin=True,
            show_nameplates=self._show_nameplates,
        )
        p.end()

    def render_export_image(
        self,
        output_width: int,
        start_row: int,
        end_row: int,
        include_wall_margin: bool,
        show_nameplates: bool,
        progress_cb=None,
    ) -> Optional[QImage]:
        _, _, top_margin, top_row_h, repeat_row_h = self.compute_layout_metrics(
            output_width, include_wall_margin=include_wall_margin
        )
        num_rows = max(1, end_row - start_row + 1)
        bottom_margin = top_margin if include_wall_margin else 0
        out_h = top_margin + top_row_h + max(0, num_rows - 1) * repeat_row_h + bottom_margin

        if out_h > 32000:
            raise ValueError(
                f"所选 {num_rows} 层在 {output_width}px 宽度下高度达 {out_h}px（超过 32000px 极限），"
                "请在导出窗口缩小「导出层范围」或降低输出宽度。"
            )

        img = QImage(output_width, out_h, QImage.Format.Format_ARGB32_Premultiplied)
        if img.isNull():
            raise MemoryError(f"无法分配 {output_width}x{out_h} 图像内存，请缩小导出层数或宽度。")
        img.fill(Qt.GlobalColor.transparent)

        p = QPainter(img)
        self._render_scene(
            p,
            output_width,
            out_h,
            start_row,
            end_row,
            1.0,
            for_export=True,
            include_wall_margin=include_wall_margin,
            show_nameplates=show_nameplates,
            progress_cb=progress_cb,
        )
        p.end()
        return img

    def _paint_hover_card(self, p: QPainter, bird_rect: QRectF, sp: ClaySpecies) -> None:
        title = sp.cn_name
        sub = f"{sp.en_name} · {sp.family}"
        foot = "点击放大检视 · 可在微调模式精调位置与缩放" if sp.collected else "暂无模型 · 点击查看详情"

        f_title = QFont("Microsoft YaHei UI", 10, QFont.Weight.Bold)
        f_sub = QFont("Microsoft YaHei UI", 8)
        fm_t = QFontMetrics(f_title)
        fm_s = QFontMetrics(f_sub)
        card_w = max(
            188,
            max(fm_t.horizontalAdvance(title), fm_s.horizontalAdvance(sub), fm_s.horizontalAdvance(foot)) + 26,
        )
        card_h = 62

        cx = bird_rect.center().x() - card_w * 0.5
        cx = max(12.0, min(self.width() - card_w - 12.0, cx))
        cy = bird_rect.top() - card_h - 8.0
        if cy < 10.0:
            cy = bird_rect.bottom() + 10.0

        rect = QRectF(cx, cy, card_w, card_h)
        p.save()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(30, 22, 14, 42))
        p.drawRoundedRect(rect.translated(0, 3), 9, 9)

        p.setBrush(QColor(253, 250, 245, 244))
        p.setPen(QPen(QColor("#D8C9B4"), 1.0))
        p.drawRoundedRect(rect, 9, 9)

        p.setFont(f_title)
        p.setPen(QColor("#292018"))
        p.drawText(
            QRectF(cx + 12, cy + 7, card_w - 24, 18),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            title,
        )

        p.setFont(f_sub)
        p.setPen(QColor("#7D6D5B"))
        p.drawText(
            QRectF(cx + 12, cy + 25, card_w - 24, 15),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            sub,
        )

        p.setPen(QColor("#2F6450") if sp.collected else QColor("#9C7644"))
        p.drawText(
            QRectF(cx + 12, cy + 41, card_w - 24, 15),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            foot,
        )
        p.restore()


class ClayShelfDemoWindow(QMainWindow):
    """Standalone Clay Bird Collection Shelf Demo Studio."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("鸟羽集 · 鸟类粘土收藏架")
        self.resize(1300, 880)

        icon_p = _resolve_icon_path()
        if icon_p is not None:
            self.setWindowIcon(QIcon(str(icon_p)))

        self._shelf_renderer = ModularShelfRenderer(DEFAULT_SHELF_PATH)
        self._sprite_cache = ClaySpriteCache()
        self._library = ClayLibraryIndex()
        self._taxonomy = TaxonomyIndex()
        self._birdtrace_dir: Optional[Path] = None
        self._active_folder: Path = _app_data_root()
        self._species_list: List[ClaySpecies] = []
        self._is_checklist_filtered: bool = False
        self._last_checklist_text: str = ""
        self._next_seq = 1
        self._syncing_inspector = False

        self._build_ui()
        self._restore_config_or_seed()

    # ---- Config & Offset Persistence ----

    def _load_app_config(self) -> dict:
        if not APP_CONFIG_PATH.is_file():
            return {}
        try:
            data = json.loads(APP_CONFIG_PATH.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _save_app_config(self) -> None:
        cfg = {
            "library_dir": str(self._library.folder) if self._library.folder else "",
            "birdtrace_model_dir": str(self._birdtrace_dir) if self._birdtrace_dir else "",
            "cols": self._cols_slider.value(),
            "show_nameplates": self._chk_plates.isChecked(),
        }
        try:
            APP_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
            APP_CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass

    def _restore_config_or_seed(self) -> None:
        cfg = self._load_app_config()
        saved_bt = str(cfg.get("birdtrace_model_dir") or "").strip()
        self._birdtrace_dir = auto_find_birdtrace_dir(saved_bt)
        if isinstance(cfg.get("cols"), int):
            self._cols_slider.setValue(max(4, min(10, cfg["cols"])))
        if isinstance(cfg.get("show_nameplates"), bool):
            self._chk_plates.setChecked(cfg["show_nameplates"])

        lib_dir_str = str(cfg.get("library_dir") or "").strip()
        if lib_dir_str and Path(lib_dir_str).is_dir():
            count = self._library.load_folder(Path(lib_dir_str))
            if count > 0:
                self._active_folder = Path(lib_dir_str)
                self._show_entire_library()
                return

        self._seed_initial_demo(count=12)

    def _offsets_file(self) -> Path:
        return self._active_folder / "clay_offsets.json"

    def _load_saved_offsets(self) -> Dict[str, dict]:
        path = self._offsets_file()
        if not path.is_file():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _apply_saved_offsets(self) -> int:
        saved = self._load_saved_offsets()
        applied = 0
        for sp in self._species_list:
            rec = saved.get(sp.offset_key())
            if isinstance(rec, dict):
                sp.offset_x = float(rec.get("dx", 0.0))
                sp.offset_y = float(rec.get("dy", 0.0))
                sp.custom_scale = float(rec.get("scale", 1.0))
                if "flip_x" in rec:
                    sp.flip_x = bool(rec["flip_x"])
                applied += 1
        return applied

    def _save_offsets(self) -> None:
        data = self._load_saved_offsets()
        for sp in self._species_list:
            key = sp.offset_key()
            is_default = (
                abs(sp.offset_x) < 1e-4
                and abs(sp.offset_y) < 1e-4
                and abs(sp.custom_scale - 1.0) < 1e-4
                and (bool(self._library.files) and not sp.flip_x)
            )
            if is_default:
                data.pop(key, None)
            else:
                data[key] = {
                    "dx": round(sp.offset_x, 4),
                    "dy": round(sp.offset_y, 4),
                    "scale": round(sp.custom_scale, 3),
                    "flip_x": bool(sp.flip_x),
                }
        try:
            self._offsets_file().parent.mkdir(parents=True, exist_ok=True)
            self._offsets_file().write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass

    # ---- UI ----

    def _build_ui(self) -> None:
        self.setStyleSheet(
            """
            QMainWindow { background-color: #EAE4D9; }
            QFrame#TopBar {
                background-color: #FAF7F2;
                border-bottom: 1px solid #DFD5C6;
            }
            QLabel#AppTitle { font-size: 16px; font-weight: 700; color: #2A221A; }
            QLabel#StatBadge {
                background-color: #EEF3F0;
                color: #275846;
                border: 1px solid #CBE0D6;
                border-radius: 12px;
                padding: 4px 12px;
                font-size: 12px;
                font-weight: 600;
            }
            QLabel#LibBadge {
                background-color: #FBF4E8;
                color: #7D5324;
                border: 1px solid #E5CEAC;
                border-radius: 12px;
                padding: 4px 10px;
                font-size: 11px;
                font-weight: 600;
            }
            QPushButton {
                background-color: #FFFFFF;
                border: 1px solid #D8CEBF;
                border-radius: 7px;
                padding: 6px 12px;
                font-size: 12px;
                font-weight: 600;
                color: #3A2F24;
            }
            QPushButton:hover { background-color: #F3ECE2; border-color: #C3B39D; }
            QPushButton#PrimaryBtn { background-color: #2E5F4D; color: #FFFFFF; border: none; }
            QPushButton#PrimaryBtn:hover { background-color: #244D3E; }
            QPushButton#ImportBtn {
                background-color: #FBF4E8;
                color: #7D5324;
                border: 1px solid #DFC59F;
            }
            QPushButton#ImportBtn:hover { background-color: #F5E8D3; }
            QPushButton#ExportBtn {
                background-color: #2E4D6B;
                color: #FFFFFF;
                border: none;
            }
            QPushButton#ExportBtn:hover { background-color: #233D56; }
            QPushButton#AuditBtn {
                background-color: #F2EFF9;
                color: #4D3780;
                border: 1px solid #C9BCE5;
            }
            QPushButton#AuditBtn:hover { background-color: #E7E0F5; }
            QPushButton#EditBtn {
                background-color: #FFFFFF;
                color: #1F6F5C;
                border: 1px solid #96C7B9;
            }
            QPushButton#EditBtn:hover { background-color: #EDF7F4; }
            QPushButton#EditBtn:checked {
                background-color: #1A7F68;
                color: #FFFFFF;
                border: 1px solid #156B57;
            }
            QComboBox {
                background-color: #FFFFFF;
                border: 1px solid #D8CEBF;
                border-radius: 7px;
                padding: 5px 10px;
                font-size: 12px;
                color: #34291F;
            }
            QCheckBox { font-size: 12px; color: #46392C; spacing: 6px; }
            QScrollArea { border: none; background-color: #EAE4D9; }
            QFrame#EditBar {
                background-color: #EFF7F4;
                border-top: 1px solid #B8DDD2;
                border-bottom: 1px solid #D5CEBF;
            }
            QFrame#StatusStrip {
                background-color: #F6F1E9;
                border-top: 1px solid #DFD5C6;
            }
            """
        )

        central = QWidget()
        self.setCentralWidget(central)
        main_lay = QVBoxLayout(central)
        main_lay.setContentsMargins(0, 0, 0, 0)
        main_lay.setSpacing(0)

        top_bar = QFrame()
        top_bar.setObjectName("TopBar")
        top_v = QVBoxLayout(top_bar)
        top_v.setContentsMargins(16, 10, 16, 10)
        top_v.setSpacing(8)

        # Row 1: Primary Studio Workflow
        row1 = QHBoxLayout()
        row1.setSpacing(8)

        title = QLabel("鸟羽集 · 粘土收藏架")
        title.setObjectName("AppTitle")
        self._stat_badge = QLabel("已展示 0 种 · 3 层木架")
        self._stat_badge.setObjectName("StatBadge")
        self._lib_badge = QLabel("模型库：内置演示")
        self._lib_badge.setObjectName("LibBadge")

        btn_checklist = QPushButton("按名录生成")
        btn_checklist.setObjectName("PrimaryBtn")
        btn_checklist.clicked.connect(self._open_checklist_dialog)

        self._btn_show_all = QPushButton("显示全部模型")
        self._btn_show_all.setVisible(False)
        self._btn_show_all.clicked.connect(self._show_entire_library)

        btn_import = QPushButton("设置模型库文件夹")
        btn_import.setObjectName("ImportBtn")
        btn_import.clicked.connect(self._choose_library_folder)

        self._btn_edit = QPushButton("位置微调模式")
        self._btn_edit.setObjectName("EditBtn")
        self._btn_edit.setCheckable(True)
        self._btn_edit.toggled.connect(self._on_edit_mode_toggled)

        btn_export = QPushButton("导出图片")
        btn_export.setObjectName("ExportBtn")
        btn_export.clicked.connect(self._export_shelf_image)

        row1.addWidget(title)
        row1.addWidget(self._stat_badge)
        row1.addWidget(self._lib_badge)
        row1.addStretch(1)
        row1.addWidget(btn_checklist)
        row1.addWidget(self._btn_show_all)
        row1.addWidget(btn_import)
        row1.addWidget(self._btn_edit)
        row1.addWidget(btn_export)
        top_v.addLayout(row1)

        # Row 2: Layout controls & utilities
        row2 = QHBoxLayout()
        row2.setSpacing(12)

        lbl_cols = QLabel("每排数量：")
        lbl_cols.setStyleSheet("font-size: 12px; color: #5C4D3D;")
        self._cols_slider = QSlider(Qt.Orientation.Horizontal)
        self._cols_slider.setRange(4, 10)
        self._cols_slider.setValue(7)
        self._cols_slider.setFixedWidth(130)
        self._cols_val = QLabel("7 只/排")
        self._cols_val.setStyleSheet("font-size: 12px; font-weight: 600; color: #2D241C; min-width: 52px;")
        self._cols_slider.valueChanged.connect(self._on_cols_changed)

        self._chk_plates = QCheckBox("木架前缘铭牌")
        self._chk_plates.setChecked(True)
        self._chk_plates.toggled.connect(self._on_plates_toggled)

        self._chk_size_var = QCheckBox("模拟体型差异")
        self._chk_size_var.setChecked(False)
        self._chk_size_var.toggled.connect(self._on_size_var_toggled)

        btn_audit = QPushButton("BirdTrace 鸟种检测")
        btn_audit.setObjectName("AuditBtn")
        btn_audit.clicked.connect(self._open_birdtrace_audit)

        btn_compress = QPushButton("批量优化 WebP")
        btn_compress.clicked.connect(self._batch_compress_webp)

        btn_add10 = QPushButton("测试 +10 只")
        btn_add10.clicked.connect(lambda: self._collect_more(10))

        btn_clear = QPushButton("清空架子")
        btn_clear.clicked.connect(self._clear_all)

        row2.addWidget(lbl_cols)
        row2.addWidget(self._cols_slider)
        row2.addWidget(self._cols_val)
        row2.addSpacing(8)
        row2.addWidget(self._chk_plates)
        row2.addWidget(self._chk_size_var)
        row2.addStretch(1)
        row2.addWidget(btn_audit)
        row2.addWidget(btn_compress)
        row2.addWidget(btn_add10)
        row2.addWidget(btn_clear)
        top_v.addLayout(row2)

        main_lay.addWidget(top_bar)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self._canvas = ClayShelfCanvas(self._shelf_renderer, self._sprite_cache)
        self._canvas.species_clicked.connect(self._on_species_clicked)
        self._canvas.selection_changed.connect(self._on_edit_selection_changed)
        self._canvas.species_adjusted.connect(self._on_species_adjusted)
        self._scroll.setWidget(self._canvas)
        main_lay.addWidget(self._scroll, 1)

        # Precision Alignment Inspector Bar
        self._edit_bar = QFrame()
        self._edit_bar.setObjectName("EditBar")
        self._edit_bar.setVisible(False)
        eb_lay = QHBoxLayout(self._edit_bar)
        eb_lay.setContentsMargins(16, 8, 16, 8)
        eb_lay.setSpacing(10)

        self._sel_lbl = QLabel("微调目标：未选择")
        self._sel_lbl.setStyleSheet("font-size: 13px; font-weight: 700; color: #165B4B; min-width: 130px;")

        lbl_x = QLabel("左右 X:")
        lbl_x.setStyleSheet("font-size: 12px; color: #245B4D;")
        self._sl_x = QSlider(Qt.Orientation.Horizontal)
        self._sl_x.setRange(-800, 800)
        self._sl_x.setFixedWidth(110)
        self._val_x = QLabel("0.0%")
        self._val_x.setStyleSheet("font-size: 12px; font-weight: 600; color: #1A473C; min-width: 44px;")
        self._sl_x.valueChanged.connect(self._on_inspector_changed)
        self._sl_x.sliderReleased.connect(self._save_offsets)

        lbl_y = QLabel("上下 Y:")
        lbl_y.setStyleSheet("font-size: 12px; color: #245B4D;")
        self._sl_y = QSlider(Qt.Orientation.Horizontal)
        self._sl_y.setRange(-500, 500)
        self._sl_y.setFixedWidth(110)
        self._val_y = QLabel("0.0%")
        self._val_y.setStyleSheet("font-size: 12px; font-weight: 600; color: #1A473C; min-width: 44px;")
        self._sl_y.valueChanged.connect(self._on_inspector_changed)
        self._sl_y.sliderReleased.connect(self._save_offsets)

        lbl_s = QLabel("缩放:")
        lbl_s.setStyleSheet("font-size: 12px; color: #245B4D;")
        self._btn_scale_down = QPushButton("−")
        self._btn_scale_down.setFixedSize(24, 24)
        self._btn_scale_down.setStyleSheet("padding: 0px; font-size: 14px;")
        self._btn_scale_down.clicked.connect(lambda: self._nudge_scale(-0.05))
        self._sl_scale = QSlider(Qt.Orientation.Horizontal)
        self._sl_scale.setRange(35, 200)
        self._sl_scale.setValue(100)
        self._sl_scale.setFixedWidth(110)
        self._btn_scale_up = QPushButton("+")
        self._btn_scale_up.setFixedSize(24, 24)
        self._btn_scale_up.setStyleSheet("padding: 0px; font-size: 14px;")
        self._btn_scale_up.clicked.connect(lambda: self._nudge_scale(0.05))
        self._val_scale = QLabel("100%")
        self._val_scale.setStyleSheet("font-size: 12px; font-weight: 600; color: #1A473C; min-width: 38px;")
        self._sl_scale.valueChanged.connect(self._on_inspector_changed)
        self._sl_scale.sliderReleased.connect(self._save_offsets)

        self._chk_flip = QCheckBox("水平镜像")
        self._chk_flip.toggled.connect(self._on_flip_toggled)

        self._chk_guides = QCheckBox("参考线")
        self._chk_guides.setChecked(True)
        self._chk_guides.toggled.connect(self._canvas.set_show_guides)

        btn_reset_one = QPushButton("重置当前")
        btn_reset_one.clicked.connect(self._reset_current_offset)

        btn_reset_all = QPushButton("重置全部微调")
        btn_reset_all.clicked.connect(self._reset_all_offsets)

        eb_lay.addWidget(self._sel_lbl)
        eb_lay.addWidget(lbl_x)
        eb_lay.addWidget(self._sl_x)
        eb_lay.addWidget(self._val_x)
        eb_lay.addWidget(lbl_y)
        eb_lay.addWidget(self._sl_y)
        eb_lay.addWidget(self._val_y)
        eb_lay.addWidget(lbl_s)
        eb_lay.addWidget(self._btn_scale_down)
        eb_lay.addWidget(self._sl_scale)
        eb_lay.addWidget(self._btn_scale_up)
        eb_lay.addWidget(self._val_scale)
        eb_lay.addWidget(self._chk_flip)
        eb_lay.addWidget(self._chk_guides)
        eb_lay.addStretch(1)
        eb_lay.addWidget(btn_reset_one)
        eb_lay.addWidget(btn_reset_all)
        main_lay.addWidget(self._edit_bar)

        status = QFrame()
        status.setObjectName("StatusStrip")
        st_lay = QHBoxLayout(status)
        st_lay.setContentsMargins(16, 6, 16, 6)
        self._hint_lbl = QLabel(
            "使用步骤：① 点击「设置模型库文件夹」指向你的粘土 PNG/WebP 目录（自动记住） → ② 点击「按名录生成」粘贴鸟名一键生成展架 → ③ 可微调对齐并导出高清图"
        )
        self._hint_lbl.setStyleSheet("font-size: 11px; color: #746452;")
        st_lay.addWidget(self._hint_lbl)
        main_lay.addWidget(status)

    # ---- Library & Checklist Generation ----

    def _choose_library_folder(self) -> None:
        start_dir = str(self._library.folder) if (self._library.folder and self._library.folder.is_dir()) else str(Path.home())
        folder = QFileDialog.getExistingDirectory(self, "选择存放鸟类粘土 PNG / WebP 的模型库文件夹", start_dir)
        if not folder:
            return
        folder_path = Path(folder)
        count = self._library.load_folder(folder_path)
        if count == 0:
            QMessageBox.warning(self, "未找到模型图片", f"所选文件夹中没有 PNG 或 WebP 图片：\n{folder}")
            return
        self._active_folder = folder_path
        self._save_app_config()
        self._show_entire_library()

    def _show_entire_library(self) -> None:
        if not self._library.files:
            self._seed_initial_demo(12)
            return
        self._sprite_cache.clear_pending_queue()
        self._is_checklist_filtered = False
        self._btn_show_all.setVisible(False)
        self._species_list.clear()
        for idx, fpath in enumerate(self._library.files):
            cn_disp, sci_norm = self._taxonomy.resolve_expected(fpath.stem)
            sci_disp = sci_norm.replace("_", " ").capitalize() if sci_norm else fpath.stem
            self._species_list.append(
                ClaySpecies(
                    species_id=f"lib_{idx:04d}",
                    cn_name=cn_disp or fpath.stem,
                    en_name=sci_disp,
                    family="本地粘土模型库",
                    image_path=str(fpath),
                    collected=True,
                    size_scale=0.95,
                    flip_x=False,
                )
            )
        self._next_seq = len(self._species_list) + 1
        restored = self._apply_saved_offsets()
        extra = f" · 已恢复 {restored} 条位置微调记录" if restored else ""
        self._hint_lbl.setText(
            f"已加载本地粘土模型库：{self._library.folder}（共 {len(self._species_list)} 种{extra}）· 点击「按名录生成」可粘贴鸟名筛选展示"
        )
        self._refresh_canvas()
        self._scroll.verticalScrollBar().setValue(0)

    def _open_birdtrace_audit(self) -> None:
        displayed = [s for s in self._canvas.displayed_items() if s.image_path and Path(s.image_path).is_file()]
        if not displayed:
            QMessageBox.information(self, "无可检测模型", "当前架子上没有可检测的图片文件，请先点击「设置模型库文件夹」。")
            return
        targets = [(s.image_path, s.cn_name) for s in displayed]
        if self._birdtrace_dir is None:
            self._birdtrace_dir = auto_find_birdtrace_dir()

        dlg = BirdTraceAuditDialog(
            targets=targets,
            taxonomy=self._taxonomy,
            initial_model_dir=self._birdtrace_dir,
            parent=self,
        )
        dlg.model_dir_changed.connect(self._on_birdtrace_dir_changed)
        dlg.preview_mismatches_requested.connect(self._show_mismatch_models_on_shelf)
        dlg.exec()

    def _on_birdtrace_dir_changed(self, new_dir: str) -> None:
        self._birdtrace_dir = Path(new_dir)
        self._save_app_config()

    def _show_mismatch_models_on_shelf(self, payload: List[Tuple[str, str, str]]) -> None:
        if not payload:
            return
        self._sprite_cache.clear_pending_queue()
        self._species_list.clear()
        for idx, (fpath, exp_cn, ai_note) in enumerate(payload):
            self._species_list.append(
                ClaySpecies(
                    species_id=f"mis_{idx:04d}",
                    cn_name=exp_cn,
                    en_name=ai_note,
                    family="BirdTrace 不符复核",
                    image_path=fpath,
                    collected=True,
                    size_scale=0.95,
                    flip_x=False,
                )
            )
        self._is_checklist_filtered = True
        self._btn_show_all.setVisible(bool(self._library.files))
        self._apply_saved_offsets()
        self._refresh_canvas()
        self._scroll.verticalScrollBar().setValue(0)
        self._hint_lbl.setText(
            f"已将 BirdTrace 判定不符的 {len(payload)} 个模型摆上木架，悬停或点击即可对照 AI 识别结果；点「显示全部模型」恢复完整库"
        )

    def _open_checklist_dialog(self) -> None:
        dlg = ChecklistGenerateDialog(self._library, initial_text=self._last_checklist_text, parent=self)
        dlg.choose_library_requested.connect(self._choose_library_folder)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return

        raw_text, matched_pairs, keep_missing = dlg.result_payload()
        self._last_checklist_text = raw_text
        self._apply_checklist_result(matched_pairs, keep_missing)

    def _apply_checklist_result(self, matched_pairs: List[Tuple[str, Optional[Path]]], keep_missing: bool) -> None:
        self._sprite_cache.clear_pending_queue()
        self._species_list.clear()
        anim_ids: List[str] = []
        matched_n = 0
        missing_n = 0

        for idx, (bird_name, fpath) in enumerate(matched_pairs):
            if fpath is None:
                missing_n += 1
                if not keep_missing:
                    continue
                sp = ClaySpecies(
                    species_id=f"chk_{idx:04d}",
                    cn_name=bird_name,
                    en_name="Missing Clay Model",
                    family="待补充模型",
                    image_path="",
                    collected=False,
                    size_scale=0.95,
                    flip_x=False,
                )
            else:
                matched_n += 1
                sp = ClaySpecies(
                    species_id=f"chk_{idx:04d}",
                    cn_name=bird_name,
                    en_name=fpath.stem if fpath.stem != bird_name else "Clay Bird Specimen",
                    family="按名录生成",
                    image_path=str(fpath),
                    collected=True,
                    size_scale=0.95,
                    flip_x=False,
                )
            self._species_list.append(sp)
            anim_ids.append(sp.species_id)

        self._is_checklist_filtered = True
        self._btn_show_all.setVisible(bool(self._library.files))
        self._canvas.set_show_uncollected_slots(keep_missing)
        self._apply_saved_offsets()
        self._refresh_canvas(animate_new_ids=anim_ids[:20])
        self._scroll.verticalScrollBar().setValue(0)

        miss_hint = f"（另有 {missing_n} 种暂未在模型库找到）" if missing_n else "（全部命中！）"
        self._hint_lbl.setText(f"已按粘贴名录生成粘土架：展示 {matched_n} 种模型{miss_hint} · 可继续点击「位置微调模式」或「导出图片」")

    # ---- Demo Seed Helpers ----

    def _pick_image_for_index(self, idx: int) -> str:
        if self._library.files:
            return str(self._library.files[idx % len(self._library.files)])
        return str(DEFAULT_OWL_PATH)

    def _make_species(self, seq: int, collected: bool = True) -> ClaySpecies:
        cat_idx = (seq - 1) % len(DEMO_SPECIES_CATALOG)
        cn, en, fam, scale = DEMO_SPECIES_CATALOG[cat_idx]
        cycle = (seq - 1) // len(DEMO_SPECIES_CATALOG)
        if cycle > 0:
            cn = f"{cn} #{cycle + 1}"
        flip = (seq % 3 == 0) and not self._library.files
        return ClaySpecies(
            species_id=f"sp_{seq:04d}",
            cn_name=cn,
            en_name=en,
            family=fam,
            image_path=self._pick_image_for_index(seq - 1),
            collected=collected,
            size_scale=scale,
            flip_x=flip,
        )

    def _seed_initial_demo(self, count: int = 12) -> None:
        self._sprite_cache.clear_pending_queue()
        self._is_checklist_filtered = False
        self._btn_show_all.setVisible(False)
        self._species_list.clear()
        self._next_seq = 1
        for i in range(count):
            sp = self._make_species(self._next_seq, collected=True)
            self._next_seq += 1
            self._species_list.append(sp)
        self._apply_saved_offsets()
        self._refresh_canvas()

    def _collect_more(self, n: int) -> None:
        newly_ids: List[str] = []
        for _ in range(n):
            sp = self._make_species(self._next_seq, collected=True)
            self._next_seq += 1
            self._species_list.append(sp)
            newly_ids.append(sp.species_id)
        self._refresh_canvas(animate_new_ids=newly_ids[:16])
        QTimer.singleShot(
            40,
            lambda: self._scroll.verticalScrollBar().setValue(
                self._scroll.verticalScrollBar().maximum()
            ),
        )

    def _clear_all(self) -> None:
        self._species_list.clear()
        self._is_checklist_filtered = bool(self._library.files)
        self._btn_show_all.setVisible(bool(self._library.files))
        self._refresh_canvas()

    def _batch_compress_webp(self) -> None:
        opt_dlg = BatchWebpOptionsDialog(self)
        if opt_dlg.exec() != QDialog.DialogCode.Accepted:
            return
        target_size, square_canvas, quality, lossless = opt_dlg.options()
        mode_desc = f"{target_size}×{target_size} 固定方图" if square_canvas else f"{target_size}×{target_size} 等比裁边"

        src_dir = QFileDialog.getExistingDirectory(
            self,
            "选择原始粘土 PNG / WebP 文件夹（不会修改原图）",
            str(self._active_folder),
        )
        if not src_dir:
            return
        dst_dir = QFileDialog.getExistingDirectory(
            self,
            f"选择 {mode_desc} WebP 的输出文件夹",
            str(Path(src_dir).parent),
        )
        if not dst_dir:
            return
        if Path(src_dir).resolve() == Path(dst_dir).resolve():
            QMessageBox.warning(self, "请选择不同目录", "为保护原图，请选择一个单独的新文件夹作为输出目录。")
            return

        files = sorted(
            [p for p in Path(src_dir).iterdir() if p.suffix.lower() in (".png", ".webp") and p.is_file()]
        )
        if not files:
            QMessageBox.information(self, "未找到图片", "所选目录中没有 PNG / WebP 图片。")
            return

        prog = QProgressDialog(f"正在批量生成 {mode_desc} 透明 WebP...", "取消", 0, len(files), self)
        prog.setWindowTitle("批量优化粘土模型")
        prog.setWindowModality(Qt.WindowModality.WindowModal)
        prog.show()

        total_src_bytes = 0
        total_dst_bytes = 0
        done = 0
        out_root = Path(dst_dir)

        for idx, fpath in enumerate(files):
            if prog.wasCanceled():
                break
            prog.setValue(idx)
            prog.setLabelText(f"正在优化 ({idx + 1}/{len(files)})：{fpath.name}")
            QApplication.processEvents()
            try:
                total_src_bytes += fpath.stat().st_size
                out_img = _render_webp_variant(str(fpath), target_size=target_size, square_canvas=square_canvas)
                if out_img is None:
                    continue
                out_file = out_root / f"{fpath.stem}.webp"
                out_img.save(out_file, format="WEBP", quality=quality, lossless=lossless, method=4)
                total_dst_bytes += out_file.stat().st_size
                done += 1
            except Exception:
                continue

        src_off = Path(src_dir) / "clay_offsets.json"
        if src_off.is_file():
            try:
                (out_root / "clay_offsets.json").write_text(src_off.read_text(encoding="utf-8"), encoding="utf-8")
            except Exception:
                pass

        prog.setValue(len(files))
        src_mb = total_src_bytes / (1024 * 1024)
        dst_mb = total_dst_bytes / (1024 * 1024)
        avg_kb = (total_dst_bytes / max(1, done)) / 1024.0
        QMessageBox.information(
            self,
            "优化完成",
            f"成功转换 {done} 张粘土模型！\n\n"
            f"输出规格：{mode_desc}（{'无损' if lossless else f'质量 {quality}'}）\n"
            f"原图总大小：{src_mb:.1f} MB\n"
            f"优化后总大小：{dst_mb:.2f} MB（平均约 {avg_kb:.1f} KB/张）\n\n"
            f"点击「设置模型库文件夹」选择输出目录即可体验秒开！",
        )

    # ---- Fine-Tuning Mode Slots ----

    def _on_edit_mode_toggled(self, checked: bool) -> None:
        self._edit_bar.setVisible(checked)
        self._canvas.set_edit_mode(checked)
        if checked:
            self._hint_lbl.setText(
                "微调模式已开启：拖拽模型身调整位置（Shift 锁定轴向）· 拖拽四角圆点直接缩放大小 · 方向键精调 · Ctrl+滚轮或底部 +/- 调缩放 · R 键重置"
            )
        else:
            self._save_offsets()
            self._hint_lbl.setText("已退出微调模式，所有位置调整已自动保存至 clay_offsets.json")

    def _on_edit_selection_changed(self, sp: Optional[ClaySpecies]) -> None:
        self._syncing_inspector = True
        try:
            if sp is None:
                self._sel_lbl.setText("微调目标：请点击任意模型")
                self._sl_x.setEnabled(False)
                self._sl_y.setEnabled(False)
                self._sl_scale.setEnabled(False)
                self._btn_scale_down.setEnabled(False)
                self._btn_scale_up.setEnabled(False)
                self._chk_flip.setEnabled(False)
            else:
                self._sel_lbl.setText(f"正在微调：{sp.cn_name}")
                self._sl_x.setEnabled(True)
                self._sl_y.setEnabled(True)
                self._sl_scale.setEnabled(True)
                self._btn_scale_down.setEnabled(True)
                self._btn_scale_up.setEnabled(True)
                self._chk_flip.setEnabled(True)
                self._sl_x.setValue(int(round(sp.offset_x * 1000)))
                self._sl_y.setValue(int(round(sp.offset_y * 1000)))
                self._sl_scale.setValue(int(round(sp.custom_scale * 100)))
                self._chk_flip.setChecked(sp.flip_x)
                self._val_x.setText(f"{sp.offset_x * 100:+.1f}%")
                self._val_y.setText(f"{sp.offset_y * 100:+.1f}%")
                self._val_scale.setText(f"{int(round(sp.custom_scale * 100))}%")
        finally:
            self._syncing_inspector = False

    def _on_species_adjusted(self, sp: ClaySpecies, should_persist: bool) -> None:
        self._on_edit_selection_changed(sp)
        if should_persist:
            self._save_offsets()

    def _on_inspector_changed(self) -> None:
        if self._syncing_inspector:
            return
        sp = self._canvas.selected_species()
        if sp is None:
            return
        sp.offset_x = round(self._sl_x.value() / 1000.0, 4)
        sp.offset_y = round(self._sl_y.value() / 1000.0, 4)
        sp.custom_scale = round(self._sl_scale.value() / 100.0, 3)
        self._val_x.setText(f"{sp.offset_x * 100:+.1f}%")
        self._val_y.setText(f"{sp.offset_y * 100:+.1f}%")
        self._val_scale.setText(f"{int(round(sp.custom_scale * 100))}%")
        self._canvas.update()

    def _nudge_scale(self, delta: float) -> None:
        sp = self._canvas.selected_species()
        if sp is None:
            return
        sp.custom_scale = round(max(0.35, min(2.00, sp.custom_scale + delta)), 3)
        self._on_edit_selection_changed(sp)
        self._save_offsets()
        self._canvas.update()

    def _on_flip_toggled(self, checked: bool) -> None:
        if self._syncing_inspector:
            return
        sp = self._canvas.selected_species()
        if sp is None:
            return
        sp.flip_x = checked
        self._save_offsets()
        self._canvas.update()

    def _reset_current_offset(self) -> None:
        sp = self._canvas.selected_species()
        if sp is None:
            return
        sp.offset_x = 0.0
        sp.offset_y = 0.0
        sp.custom_scale = 1.0
        self._on_edit_selection_changed(sp)
        self._save_offsets()
        self._canvas.update()

    def _reset_all_offsets(self) -> None:
        ans = QMessageBox.question(
            self,
            "确认重置全部微调",
            "确定要将当前架子上所有模型的位置偏移与缩放都恢复默认吗？",
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        for sp in self._species_list:
            sp.offset_x = 0.0
            sp.offset_y = 0.0
            sp.custom_scale = 1.0
        self._save_offsets()
        self._on_edit_selection_changed(self._canvas.selected_species())
        self._canvas.update()

    # ---- High-Resolution Export ----

    def _export_shelf_image(self) -> None:
        total_rows = self._canvas.row_count()
        dlg = ExportShelfDialog(total_rows, self._chk_plates.isChecked(), self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return

        out_w, fmt, start_row, end_row, include_wall, show_plates = dlg.export_options()
        ext_map = {
            "PNG": ("png", "PNG 图片 (*.png)"),
            "JPG": ("jpg", "JPEG 图片 (*.jpg)"),
            "WEBP": ("webp", "WebP 图片 (*.webp)"),
        }
        ext, flt = ext_map[fmt]
        default_name = f"鸟羽集_粘土收藏架_{start_row + 1}-{end_row + 1}层.{ext}"
        save_path, _ = QFileDialog.getSaveFileName(
            self,
            "保存粘土收藏架图片",
            str(self._active_folder / default_name),
            flt,
        )
        if not save_path:
            return

        num_rows = end_row - start_row + 1
        prog = QProgressDialog("正在渲染高清木架与粘土模型...", "取消", 0, num_rows, self)
        prog.setWindowTitle("导出图片")
        prog.setWindowModality(Qt.WindowModality.WindowModal)
        prog.show()

        cancelled = False

        def _on_row_progress(cur: int, total: int) -> bool:
            nonlocal cancelled
            if prog.wasCanceled():
                cancelled = True
                return False
            prog.setValue(cur)
            prog.setLabelText(f"正在高清渲染第 {start_row + cur + 1} / {end_row + 1} 层...")
            QApplication.processEvents()
            return True

        try:
            qimg = self._canvas.render_export_image(
                output_width=out_w,
                start_row=start_row,
                end_row=end_row,
                include_wall_margin=include_wall,
                show_nameplates=show_plates,
                progress_cb=_on_row_progress,
            )
            if cancelled or qimg is None:
                prog.close()
                return

            prog.setValue(num_rows)
            prog.setLabelText("正在写入图片文件...")
            QApplication.processEvents()

            quality = 95 if fmt == "JPG" else (90 if fmt == "WEBP" else -1)
            ok = qimg.save(save_path, fmt if fmt != "JPG" else "JPEG", quality)
            prog.close()

            if not ok:
                QMessageBox.critical(self, "导出失败", f"无法写入文件：\n{save_path}")
                return

            size_mb = Path(save_path).stat().st_size / (1024 * 1024)
            msg = QMessageBox(self)
            msg.setWindowTitle("导出成功")
            msg.setIcon(QMessageBox.Icon.Information)
            msg.setText(
                f"粘土收藏架高清图片已保存！\n\n"
                f"文件：{save_path}\n"
                f"尺寸：{qimg.width()} × {qimg.height()} px\n"
                f"大小：{size_mb:.2f} MB"
            )
            btn_open = msg.addButton("打开所在文件夹", QMessageBox.ButtonRole.ActionRole)
            msg.addButton("确定", QMessageBox.ButtonRole.AcceptRole)
            msg.exec()
            if msg.clickedButton() == btn_open and sys.platform == "win32":
                subprocess.Popen(["explorer", "/select,", str(Path(save_path).resolve())])
        except Exception as exc:
            prog.close()
            QMessageBox.critical(self, "导出失败", str(exc))

    # ---- General Slots ----

    def _on_cols_changed(self, val: int) -> None:
        self._cols_val.setText(f"{val} 只/排")
        self._canvas.set_columns(val)
        self._update_badge()
        self._save_app_config()

    def _on_plates_toggled(self, checked: bool) -> None:
        self._canvas.set_show_nameplates(checked)
        self._save_app_config()

    def _on_size_var_toggled(self, checked: bool) -> None:
        self._canvas.set_vary_sizes(checked)

    def _on_species_clicked(self, species_id: str) -> None:
        target = next((s for s in self._species_list if s.species_id == species_id), None)
        if target is None:
            return
        dlg = ClayInspectDialog(target, self._sprite_cache, self)
        dlg.toggle_collect_requested.connect(self._toggle_species_collected)
        dlg.exec()

    def _toggle_species_collected(self, species_id: str) -> None:
        for sp in self._species_list:
            if sp.species_id == species_id:
                sp.collected = not sp.collected
                anim = [sp.species_id] if sp.collected else None
                self._refresh_canvas(animate_new_ids=anim)
                break

    def _refresh_canvas(self, animate_new_ids: Optional[List[str]] = None) -> None:
        self._canvas.set_items(self._species_list, animate_new_ids=animate_new_ids)
        self._update_badge()

    def _update_badge(self) -> None:
        shown_n = len(self._canvas.displayed_items())
        rows = self._canvas.row_count()
        mode_tag = "名录筛选" if self._is_checklist_filtered else "已展示"
        self._stat_badge.setText(f"{mode_tag} {shown_n} 种 · 共 {rows} 层木架")
        if self._library.files:
            self._lib_badge.setText(f"模型库：{len(self._library.files)} 种")
        else:
            self._lib_badge.setText("模型库：内置演示")


def main() -> int:
    os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "1")
    if os.name == "nt":
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("BirdGalleryStudio.ClayShelfDemo.1")
        except Exception:
            pass
    app = QApplication(sys.argv)
    app.setFont(QFont("Microsoft YaHei UI", 9))
    icon_p = _resolve_icon_path()
    if icon_p is not None:
        app.setWindowIcon(QIcon(str(icon_p)))

    win = ClayShelfDemoWindow()
    win.show()

    # Optional headless smoke test hook (used to verify both .py and frozen .exe!)
    shot_path = os.environ.get("CLAY_DEMO_SCREENSHOT")
    smoke_mode = os.environ.get("CLAY_DEMO_SMOKE") == "1"
    if shot_path or smoke_mode:
        def _verify() -> None:
            if os.environ.get("CLAY_DEMO_OPEN_CHECKLIST") == "1":
                dlg = ChecklistGenerateDialog(
                    win._library,
                    initial_text="1. 仓鸮 2只\n2. 普通翠鸟\n3. 戴胜、北长尾山雀\n4. 红胁蓝尾鸲",
                    parent=win,
                )
                dlg.show()
                QApplication.processEvents()
                if shot_path:
                    dlg.grab().save(shot_path)
                dlg.close()
            elif os.environ.get("CLAY_DEMO_OPEN_WEBP_OPT") == "1":
                dlg = BatchWebpOptionsDialog(parent=win)
                dlg.show()
                QApplication.processEvents()
                if shot_path:
                    dlg.grab().save(shot_path)
                dlg.close()
            else:
                QApplication.processEvents()
                if shot_path:
                    win.grab().save(shot_path)
            app.quit()

        QTimer.singleShot(650, _verify)

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
