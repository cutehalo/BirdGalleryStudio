"""Optional local offline AI bird species identification using BirdTrace-FastViT-MA36-10K (ONNX).

Attribution & License Notice:
- Model: `warden123/BirdTrace-FastViT-MA36-10K` (CC BY-NC 4.0 — non-commercial research,
  education, biodiversity conservation, and personal birding use only).
- Weights (`model.onnx` + `classes.json`) are NEVER bundled in the app or repository; users
  explicitly download or import them locally into `.bird_gallery_cache/models/birdtrace_fastvit_ma36/`.
- Per official `preprocessor_config.json`, `model.onnx` embeds ImageNet normalization internally,
  so inputs MUST be float32 RGB in `[0.0, 1.0]` (`uint8 / 255.0`), NCHW `[1, 3, 384, 384]`.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import sys
import threading
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np
from PIL import Image, ImageOps

from bird_gallery.china_regions import normalize_province_name
from bird_gallery.image_io import is_raw_file, load_preview_image
from bird_gallery.paths import resolve_app_data_dir
from bird_gallery.taxonomy import TaxonEntry, TaxonomyMapper

BIRDTRACE_MODEL_SUBDIR = "birdtrace_fastvit_ma36"
BIRDTRACE_MODEL_FILENAME = "model.onnx"
BIRDTRACE_CLASSES_FILENAME = "classes.json"
BIRDTRACE_INPUT_SIZE = 384
BIRDTRACE_MIN_ONNX_BYTES = 1_000_000  # Sanity check: real model.onnx is ~222 MB

BIRDTRACE_REPO_ID = "warden123/BirdTrace-FastViT-MA36-10K"
BIRDTRACE_LICENSE_LABEL = "CC BY-NC 4.0（仅限个人/科研/非商业使用）"

BIRDTRACE_MIRRORS: dict[str, str] = {
    "hf": f"https://huggingface.co/{BIRDTRACE_REPO_ID}/resolve/main",
    "hf_mirror": f"https://hf-mirror.com/{BIRDTRACE_REPO_ID}/resolve/main",
}

_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
_PROVINCE_BIRDS_CACHE: dict[str, frozenset[str]] | None = None


def _resolve_bundled_province_birds_json() -> Path | None:
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        cand = Path(meipass) / "data" / "china_province_birds.json"
        if cand.is_file():
            return cand
    repo_cand = Path(__file__).resolve().parents[2] / "data" / "china_province_birds.json"
    if repo_cand.is_file():
        return repo_cand
    return None


def load_china_province_birds() -> dict[str, frozenset[str]]:
    """Load bundled offline 34-province Chinese bird species distribution map (`province -> frozenset[cn_name]`)."""
    global _PROVINCE_BIRDS_CACHE
    if _PROVINCE_BIRDS_CACHE is not None:
        return _PROVINCE_BIRDS_CACHE
    out: dict[str, frozenset[str]] = {}
    path = _resolve_bundled_province_birds_json()
    if path is not None:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            provs = raw.get("provinces") if isinstance(raw, dict) else None
            if isinstance(provs, dict):
                for prov, species_list in provs.items():
                    norm_p = normalize_province_name(str(prov)) or str(prov).strip()
                    if norm_p and isinstance(species_list, list):
                        out[norm_p] = frozenset(str(s).strip() for s in species_list if s)
        except (OSError, ValueError, TypeError):
            pass
    _PROVINCE_BIRDS_CACHE = out
    return out


def get_province_species_count(province_name: str) -> int:
    norm_p = normalize_province_name(province_name) or province_name.strip()
    return len(load_china_province_birds().get(norm_p, ()))


def _norm_en_key(text: str) -> str:
    """Normalize English bird common names across apostrophe/underscore/hyphen/Grey-Gray variants."""
    s = (text or "").strip().lower()
    s = s.replace("grey", "gray")
    return _NON_ALNUM_RE.sub("", s)


@dataclass(frozen=True, slots=True)
class BirdTraceModelStatus:
    """Installation & runtime readiness summary for the optional BirdTrace ONNX model pack."""

    installed: bool
    onnxruntime_available: bool
    model_dir: Path
    model_path: Path
    classes_path: Path
    model_size_mb: float = 0.0
    species_count: int = 0


@dataclass(frozen=True, slots=True)
class BirdTracePrediction:
    """Single Top-K species candidate returned by BirdTrace-FastViT-MA36-10K."""

    rank: int
    class_index: int
    raw_species_name: str
    common_name_cn: str
    scientific_name: str
    common_name_en: str
    order_cn: str
    family_cn: str
    in_china: bool
    confidence: float  # 0.0 .. 1.0
    matched_taxonomy: bool = True
    in_selected_region: bool = False
    region_badge: str = ""

    @property
    def display_name(self) -> str:
        return self.common_name_cn or self.common_name_en or self.raw_species_name


@dataclass(frozen=True, slots=True)
class BirdTraceInferenceResult:
    """Complete inference output including Top-K candidates, timing, and region info."""

    predictions: list[BirdTracePrediction]
    elapsed_ms: float
    used_crop: bool
    provider: str = "CPUExecutionProvider"
    region_label: str = "全国"


def is_onnxruntime_available() -> bool:
    return importlib.util.find_spec("onnxruntime") is not None


def resolve_birdtrace_model_dir(data_dir: str | Path | None = None) -> Path:
    base = Path(data_dir).resolve() if data_dir is not None else resolve_app_data_dir()
    return base / ".bird_gallery_cache" / "models" / BIRDTRACE_MODEL_SUBDIR


def get_birdtrace_status(data_dir: str | Path | None = None) -> BirdTraceModelStatus:
    model_dir = resolve_birdtrace_model_dir(data_dir)
    model_path = model_dir / BIRDTRACE_MODEL_FILENAME
    classes_path = model_dir / BIRDTRACE_CLASSES_FILENAME
    ort_ok = is_onnxruntime_available()

    size_mb = 0.0
    model_ok = False
    if model_path.is_file():
        try:
            sz = model_path.stat().st_size
            size_mb = sz / (1024.0 * 1024.0)
            model_ok = sz >= BIRDTRACE_MIN_ONNX_BYTES
        except OSError:
            model_ok = False

    species_count = 0
    classes_ok = False
    if classes_path.is_file():
        try:
            raw = json.loads(classes_path.read_text(encoding="utf-8"))
            if isinstance(raw, list) and len(raw) > 0:
                species_count = len(raw)
                classes_ok = True
        except (OSError, ValueError, TypeError):
            classes_ok = False

    return BirdTraceModelStatus(
        installed=bool(ort_ok and model_ok and classes_ok),
        onnxruntime_available=ort_ok,
        model_dir=model_dir,
        model_path=model_path,
        classes_path=classes_path,
        model_size_mb=size_mb,
        species_count=species_count,
    )


def is_birdtrace_installed(data_dir: str | Path | None = None) -> bool:
    return get_birdtrace_status(data_dir).installed


def import_birdtrace_from_folder(
    source_dir: str | Path,
    data_dir: str | Path | None = None,
) -> BirdTraceModelStatus:
    """Import user-downloaded `model.onnx` and `classes.json` from a local folder."""
    src = Path(source_dir).expanduser().resolve()
    src_model = src / BIRDTRACE_MODEL_FILENAME
    src_classes = src / BIRDTRACE_CLASSES_FILENAME
    if not src_model.is_file():
        raise FileNotFoundError(f"目录中未找到 {BIRDTRACE_MODEL_FILENAME}：{src}")
    if not src_classes.is_file():
        raise FileNotFoundError(f"目录中未找到 {BIRDTRACE_CLASSES_FILENAME}：{src}")
    if src_model.stat().st_size < BIRDTRACE_MIN_ONNX_BYTES:
        raise ValueError(f"{BIRDTRACE_MODEL_FILENAME} 文件大小异常，请确认已完整下载（约 220 MB）。")

    # Validate classes.json parses cleanly before copying
    raw_cls = json.loads(src_classes.read_text(encoding="utf-8"))
    if not isinstance(raw_cls, list) or not raw_cls:
        raise ValueError(f"{BIRDTRACE_CLASSES_FILENAME} 格式无效，应包含鸟种类别列表。")

    dest_dir = resolve_birdtrace_model_dir(data_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_model = dest_dir / BIRDTRACE_MODEL_FILENAME
    dest_classes = dest_dir / BIRDTRACE_CLASSES_FILENAME

    if src_model.resolve() != dest_model.resolve():
        shutil.copy2(src_model, dest_model)
    if src_classes.resolve() != dest_classes.resolve():
        shutil.copy2(src_classes, dest_classes)

    clear_cached_classifier()
    return get_birdtrace_status(data_dir)


def _download_file_atomic(
    url: str,
    dest: Path,
    *,
    file_label: str,
    on_progress: Callable[[str, int, int], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "BirdGalleryStudio/1.4"})
    try:
        from bird_gallery.net_ssl import urlopen_resilient

        with urlopen_resilient(req, timeout=30) as resp:
            total_hdr = resp.headers.get("Content-Length")
            total = int(total_hdr) if total_hdr and total_hdr.isdigit() else 0
            downloaded = 0
            last_emit = 0.0
            with part.open("wb") as fh:
                while True:
                    if should_cancel and should_cancel():
                        raise RuntimeError("已取消下载")
                    chunk = resp.read(256 * 1024)
                    if not chunk:
                        break
                    fh.write(chunk)
                    downloaded += len(chunk)
                    now = time.monotonic()
                    if on_progress and (now - last_emit >= 0.12 or (total and downloaded >= total)):
                        on_progress(file_label, downloaded, total)
                        last_emit = now
        if on_progress:
            on_progress(file_label, downloaded, total or downloaded)
        os.replace(part, dest)
    except Exception:
        part.unlink(missing_ok=True)
        raise


def download_birdtrace_model(
    data_dir: str | Path | None = None,
    *,
    mirror: str = "hf",
    on_progress: Callable[[str, int, int], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> BirdTraceModelStatus:
    """Download `classes.json` and `model.onnx` from Hugging Face (or HF-Mirror) atomically."""
    base_url = BIRDTRACE_MIRRORS.get(mirror, BIRDTRACE_MIRRORS["hf"])
    dest_dir = resolve_birdtrace_model_dir(data_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)

    _download_file_atomic(
        f"{base_url}/{BIRDTRACE_CLASSES_FILENAME}",
        dest_dir / BIRDTRACE_CLASSES_FILENAME,
        file_label=BIRDTRACE_CLASSES_FILENAME,
        on_progress=on_progress,
        should_cancel=should_cancel,
    )
    _download_file_atomic(
        f"{base_url}/{BIRDTRACE_MODEL_FILENAME}",
        dest_dir / BIRDTRACE_MODEL_FILENAME,
        file_label=BIRDTRACE_MODEL_FILENAME,
        on_progress=on_progress,
        should_cancel=should_cancel,
    )

    clear_cached_classifier()
    status = get_birdtrace_status(data_dir)
    if not status.installed:
        raise RuntimeError("模型文件已下载，但当前环境缺少 onnxruntime 或文件校验未通过。")
    return status


def uninstall_birdtrace_model(data_dir: str | Path | None = None) -> bool:
    """Remove locally installed BirdTrace model files and release any loaded ONNX session."""
    clear_cached_classifier()
    model_dir = resolve_birdtrace_model_dir(data_dir)
    if not model_dir.exists():
        return False
    shutil.rmtree(model_dir, ignore_errors=True)
    return not model_dir.exists()


def prepare_birdtrace_tensor(
    image: Image.Image,
    *,
    crop_box_norm: tuple[float, float, float, float] | None = None,
    input_size: int = BIRDTRACE_INPUT_SIZE,
) -> np.ndarray:
    """Crop (optional normalized box), aspect-pad to 384x384, and return float32 NCHW `[1,3,384,384]` in `[0,1]`.

    Per official `BirdTrace-FastViT-MA36-10K` `preprocessor_config.json`, `model.onnx` embeds
    ImageNet mean/std normalization inside the graph, so inputs must stay in `[0.0, 1.0]`.
    """
    rgb = image.convert("RGB")
    w, h = rgb.size
    if crop_box_norm is not None and w > 1 and h > 1:
        nx1, ny1, nx2, ny2 = crop_box_norm
        x1 = max(0, min(w - 1, int(round(min(nx1, nx2) * w))))
        y1 = max(0, min(h - 1, int(round(min(ny1, ny2) * h))))
        x2 = max(x1 + 1, min(w, int(round(max(nx1, nx2) * w))))
        y2 = max(y1 + 1, min(h, int(round(max(ny1, ny2) * h))))
        if (x2 - x1) >= 4 and (y2 - y1) >= 4:
            rgb = rgb.crop((x1, y1, x2, y2))

    # Preserve aspect ratio via soft neutral-mean letterbox padding so long bills/tails aren't squashed
    cw, ch = rgb.size
    if cw != ch:
        small = rgb.resize((16, 16), Image.Resampling.BILINEAR)
        arr_bg = np.asarray(small, dtype=np.float32).mean(axis=(0, 1))
        pad_color = (int(arr_bg[0]), int(arr_bg[1]), int(arr_bg[2]))
        rgb = ImageOps.pad(
            rgb,
            (input_size, input_size),
            method=Image.Resampling.BICUBIC,
            color=pad_color,
        )
    elif cw != input_size:
        rgb = rgb.resize((input_size, input_size), Image.Resampling.BICUBIC)

    arr = np.asarray(rgb, dtype=np.float32) * (1.0 / 255.0)
    # HWC -> NCHW contiguous float32
    tensor = np.ascontiguousarray(np.transpose(arr, (2, 0, 1))[None, :, :, :], dtype=np.float32)
    return tensor


def load_oriented_pil_for_ai(photo_path: str | Path) -> Image.Image:
    """Load an EXIF-oriented RGB PIL image matching the Loupe canvas geometry (supports RAW + JPG/PNG/WebP)."""
    p = Path(photo_path)
    if is_raw_file(p):
        return load_preview_image(p, max_edge=2048).convert("RGB")
    with Image.open(p) as im:
        oriented = ImageOps.exif_transpose(im)
        return oriented.convert("RGB")


class BirdTraceClassifier:
    """Thread-safe local ONNX runner for BirdTrace-FastViT-MA36-10K with TaxonomyMapper alignment."""

    def __init__(
        self,
        model_dir: str | Path,
        taxonomy: TaxonomyMapper | None = None,
    ) -> None:
        self.model_dir = Path(model_dir).resolve()
        self.model_path = self.model_dir / BIRDTRACE_MODEL_FILENAME
        self.classes_path = self.model_dir / BIRDTRACE_CLASSES_FILENAME
        self.taxonomy = taxonomy or TaxonomyMapper()

        self._lock = threading.Lock()
        self._session = None
        self._input_name: str = "image"
        self._provider: str = "CPUExecutionProvider"
        self._class_names: list[str] = []
        self._class_taxa: list[TaxonEntry | None] = []
        self._china_mask: np.ndarray | None = None
        self._province_masks: dict[str, np.ndarray] = {}

    def _build_taxonomy_alignment(self, raw_classes: list[dict[str, object]]) -> None:
        entries = self.taxonomy.all_entries(china_only=False)
        by_en_norm: dict[str, TaxonEntry] = {}
        for entry in entries:
            if entry.common_name_en:
                key = _norm_en_key(entry.common_name_en)
                # Prefer China checklist entries on collision
                if key not in by_en_norm or (entry.in_china and not by_en_norm[key].in_china):
                    by_en_norm[key] = entry

        # Sort records by explicit `index` field to guarantee alignment with output logits
        ordered = sorted(raw_classes, key=lambda item: int(item.get("index", 0)))
        names: list[str] = []
        taxa: list[TaxonEntry | None] = []
        china_flags = np.zeros(len(ordered), dtype=np.bool_)

        for idx, item in enumerate(ordered):
            raw_name = str(item.get("species_name") or "").strip()
            clean_en = raw_name.replace("_", " ").strip()
            names.append(clean_en)

            norm = _norm_en_key(clean_en)
            taxon = by_en_norm.get(norm)
            if taxon is None and norm.startswith("eurasian"):
                taxon = by_en_norm.get(norm[len("eurasian") :])
            if taxon is None and norm.startswith("common"):
                taxon = by_en_norm.get(norm[len("common") :])
            taxa.append(taxon)
            if taxon is not None and taxon.in_china:
                china_flags[idx] = True

        self._class_names = names
        self._class_taxa = taxa
        self._china_mask = china_flags
        self._province_masks.clear()

    def _get_province_mask(self, province_name: str) -> np.ndarray | None:
        norm_p = normalize_province_name(province_name) or province_name.strip()
        if not norm_p:
            return None
        cached = self._province_masks.get(norm_p)
        if cached is not None:
            return cached
        sp_set = load_china_province_birds().get(norm_p)
        if not sp_set or not self._class_taxa:
            return None
        mask = np.zeros(len(self._class_taxa), dtype=np.bool_)
        for idx, taxon in enumerate(self._class_taxa):
            if taxon is not None and taxon.common_name_cn in sp_set:
                mask[idx] = True
        self._province_masks[norm_p] = mask
        return mask

    def ensure_loaded(self) -> None:
        if self._session is not None:
            return
        with self._lock:
            if self._session is not None:
                return
            if not self.model_path.is_file() or not self.classes_path.is_file():
                raise FileNotFoundError(f"未找到 BirdTrace 模型文件：{self.model_dir}")

            raw_classes = json.loads(self.classes_path.read_text(encoding="utf-8"))
            self._build_taxonomy_alignment(raw_classes)

            import onnxruntime as ort

            avail = set(ort.get_available_providers())
            providers: list[str] = []
            for pref in ("CoreMLExecutionProvider", "DmlExecutionProvider", "CUDAExecutionProvider", "CPUExecutionProvider"):
                if pref in avail:
                    providers.append(pref)
            if not providers:
                providers = ["CPUExecutionProvider"]

            opts = ort.SessionOptions()
            opts.intra_op_num_threads = max(1, min(6, os.cpu_count() or 4))
            opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL

            self._session = ort.InferenceSession(str(self.model_path), sess_options=opts, providers=providers)
            self._input_name = self._session.get_inputs()[0].name
            active_provs = self._session.get_providers()
            self._provider = active_provs[0] if active_provs else "CPUExecutionProvider"

    def predict_pil(
        self,
        image: Image.Image,
        *,
        crop_box_norm: tuple[float, float, float, float] | None = None,
        top_k: int = 5,
        region: str = "china",
        prefer_china: bool | None = None,
        china_logit_boost: float = 1.8,
        province_logit_boost: float = 2.8,
    ) -> BirdTraceInferenceResult:
        self.ensure_loaded()
        assert self._session is not None

        if prefer_china is not None:
            eff_region = "china" if prefer_china else "world"
        else:
            eff_region = (region or "china").strip()

        t0 = time.perf_counter()
        tensor = prepare_birdtrace_tensor(image, crop_box_norm=crop_box_norm)
        outputs = self._session.run(None, {self._input_name: tensor})
        logits = np.asarray(outputs[0], dtype=np.float32).reshape(-1)

        prov_mask: np.ndarray | None = None
        region_label = "全球"
        adj = logits.copy()

        if eff_region == "world":
            region_label = "全球"
        elif eff_region == "china":
            region_label = "全国"
            if self._china_mask is not None and len(self._china_mask) == len(logits):
                adj[self._china_mask] += float(china_logit_boost)
        else:
            norm_prov = normalize_province_name(eff_region) or eff_region
            region_label = norm_prov
            prov_mask = self._get_province_mask(norm_prov)
            if self._china_mask is not None and len(self._china_mask) == len(logits):
                # Tier 2: Chinese species recorded in other provinces still get a mild boost
                adj[self._china_mask] += 0.9
            if prov_mask is not None and len(prov_mask) == len(logits):
                # Tier 1: Species with recorded distribution in the selected province
                adj[prov_mask] += float(province_logit_boost) - 0.9

        # Numerically stable softmax
        adj = adj - float(np.max(adj))
        exp_v = np.exp(adj)
        probs = exp_v / float(np.sum(exp_v))

        k = max(1, min(int(top_k), len(probs)))
        top_indices = np.argpartition(probs, -k)[-k:]
        top_indices = top_indices[np.argsort(probs[top_indices])[::-1]]

        preds: list[BirdTracePrediction] = []
        for rank_i, cls_idx_np in enumerate(top_indices, start=1):
            cls_idx = int(cls_idx_np)
            raw_en = self._class_names[cls_idx] if cls_idx < len(self._class_names) else f"Class #{cls_idx}"
            taxon = self._class_taxa[cls_idx] if cls_idx < len(self._class_taxa) else None
            in_cn = bool(taxon is not None and taxon.in_china)
            in_prov = bool(prov_mask is not None and cls_idx < len(prov_mask) and prov_mask[cls_idx])

            if eff_region == "world":
                in_reg = True
                badge = "中国" if in_cn else ""
            elif eff_region == "china":
                in_reg = in_cn
                badge = "中国" if in_cn else "域外"
            else:
                in_reg = in_prov
                if in_prov:
                    badge = "本省分布"
                elif in_cn:
                    badge = "国内其他"
                else:
                    badge = "域外"

            if taxon is not None:
                preds.append(
                    BirdTracePrediction(
                        rank=rank_i,
                        class_index=cls_idx,
                        raw_species_name=raw_en,
                        common_name_cn=taxon.common_name_cn,
                        scientific_name=taxon.scientific_name,
                        common_name_en=taxon.common_name_en or raw_en,
                        order_cn=taxon.order_cn,
                        family_cn=taxon.family_cn,
                        in_china=in_cn,
                        confidence=float(probs[cls_idx]),
                        matched_taxonomy=True,
                        in_selected_region=in_reg,
                        region_badge=badge,
                    )
                )
            else:
                preds.append(
                    BirdTracePrediction(
                        rank=rank_i,
                        class_index=cls_idx,
                        raw_species_name=raw_en,
                        common_name_cn=raw_en,
                        scientific_name="",
                        common_name_en=raw_en,
                        order_cn="",
                        family_cn="",
                        in_china=False,
                        confidence=float(probs[cls_idx]),
                        matched_taxonomy=False,
                        in_selected_region=(eff_region == "world"),
                        region_badge="" if eff_region == "world" else "域外",
                    )
                )

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return BirdTraceInferenceResult(
            predictions=preds,
            elapsed_ms=elapsed_ms,
            used_crop=crop_box_norm is not None,
            provider=self._provider,
            region_label=region_label,
        )

    def predict_path(
        self,
        photo_path: str | Path,
        *,
        crop_box_norm: tuple[float, float, float, float] | None = None,
        top_k: int = 5,
        region: str = "china",
        prefer_china: bool | None = None,
        exposure_boost=None,
    ) -> BirdTraceInferenceResult:
        pil_img = load_oriented_pil_for_ai(photo_path)
        if exposure_boost is not None and not exposure_boost.is_identity:
            from bird_gallery.exposure_boost import apply_exposure_boost_pil

            pil_img = apply_exposure_boost_pil(pil_img, exposure_boost)
        return self.predict_pil(
            pil_img,
            crop_box_norm=crop_box_norm,
            top_k=top_k,
            region=region,
            prefer_china=prefer_china,
        )


_CACHE_LOCK = threading.Lock()
_CACHED_CLASSIFIER: BirdTraceClassifier | None = None
_CACHED_DIR: Path | None = None
_CACHED_STD: str | None = None


def get_cached_classifier(
    data_dir: str | Path | None = None,
    taxonomy: TaxonomyMapper | None = None,
) -> BirdTraceClassifier:
    global _CACHED_CLASSIFIER, _CACHED_DIR, _CACHED_STD
    model_dir = resolve_birdtrace_model_dir(data_dir)
    req_std = getattr(taxonomy, "display_standard", None) if taxonomy is not None else None
    with _CACHE_LOCK:
        if _CACHED_CLASSIFIER is None or _CACHED_DIR != model_dir:
            _CACHED_CLASSIFIER = BirdTraceClassifier(model_dir, taxonomy=taxonomy)
            _CACHED_DIR = model_dir
            _CACHED_STD = req_std
        elif taxonomy is not None and req_std is not None and req_std != _CACHED_STD:
            _CACHED_CLASSIFIER._taxonomy = taxonomy
            _CACHED_CLASSIFIER._build_taxonomy_alignment()
            _CACHED_STD = req_std
        return _CACHED_CLASSIFIER


def clear_cached_classifier() -> None:
    global _CACHED_CLASSIFIER, _CACHED_DIR, _CACHED_STD
    with _CACHE_LOCK:
        _CACHED_CLASSIFIER = None
        _CACHED_DIR = None
        _CACHED_STD = None
