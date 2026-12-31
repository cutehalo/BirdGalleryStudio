"""Session-only Dual-Evidence Bird Focus Evaluation Engine for Bird Gallery Studio.

Combines:
1. Local ONNX YOLO11-seg bird body segmentation (with AF-guided 2.2x zoom fallback for distant birds)
2. 1:1 native-pixel noise-immune Structure-Tensor Coherent Edge-Slope sharpness inside eroded bird mask
3. Multi-brand Camera AF focus point hit check & foreground branch / background focus-steal verification
4. Automatic RAW + JPG same-stem pairing (evaluates once per pair and binds identical verdict to both)

Results are ephemeral in-memory session data only (never persisted to SQLite).
"""

from __future__ import annotations

import io
import math
import os
import time
import urllib.request
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable

import numpy as np
from PIL import Image, ImageOps

from bird_gallery.focus_point import FocusBox, FocusPointInfo, extract_focus_points
from bird_gallery.image_io import is_raw_file
from bird_gallery.paths import resolve_app_data_dir

COCO_BIRD_CLASS_ID = 14
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff", ".bmp"}
RAW_EXTENSIONS = {".arw", ".cr2", ".cr3", ".nef", ".nrw", ".raf", ".dng", ".orf", ".rw2", ".pef", ".srw"}
SUPPORTED_EXTENSIONS = IMAGE_EXTENSIONS | RAW_EXTENSIONS

FOCUS_MODEL_SUBDIR = "focus_detector"
FOCUS_MIN_ONNX_BYTES = 2_000_000

FOCUS_MODEL_CATALOG: dict[str, dict[str, str]] = {
    "yolo11s-seg": {
        "filename": "yolo11s-seg.onnx",
        "label": "高精度 YOLO11s-seg (39 MB · 推荐)",
        "url": "https://huggingface.co/unileon-robotics/YOLO11-ONNX/resolve/main/yolo11s-seg.onnx",
        "mirror_url": "https://hf-mirror.com/unileon-robotics/YOLO11-ONNX/resolve/main/yolo11s-seg.onnx",
    },
    "yolo11n-seg": {
        "filename": "yolo11n-seg.onnx",
        "label": "极速版 YOLO11n-seg (11 MB)",
        "url": "https://huggingface.co/unileon-robotics/YOLO11-ONNX/resolve/main/yolo11n-seg.onnx",
        "mirror_url": "https://hf-mirror.com/unileon-robotics/YOLO11-ONNX/resolve/main/yolo11n-seg.onnx",
    },
}

VERDICT_SHARP = "sharp"
VERDICT_MARGINAL = "marginal"
VERDICT_OUT_OF_FOCUS = "out_of_focus"
VERDICT_NO_BIRD = "no_bird"
VERDICT_ERROR = "error"


def norm_photo_key(file_path: str | Path) -> str:
    """Canonical case/separator-normalized file path key for session-only focus result binding."""
    return os.path.normcase(os.path.normpath(str(file_path)))


def resolve_focus_model_dir(data_dir: str | Path | None = None) -> Path:
    """Resolve local cache folder for focus ONNX models (reuses app data dir or repo cache)."""
    base = Path(data_dir).resolve() if data_dir is not None else resolve_app_data_dir()
    primary = base / ".bird_gallery_cache" / "models" / FOCUS_MODEL_SUBDIR
    if primary.is_dir():
        return primary
    # Fallback check for repo-root cache during local development
    repo_cand = Path(__file__).resolve().parents[2] / ".bird_gallery_cache" / "models" / FOCUS_MODEL_SUBDIR
    if repo_cand.is_dir():
        return repo_cand
    return primary


def find_existing_focus_model(model_key: str, data_dir: str | Path | None = None) -> Path | None:
    spec = FOCUS_MODEL_CATALOG.get(model_key, FOCUS_MODEL_CATALOG["yolo11s-seg"])
    fname = spec["filename"]
    candidates = [resolve_focus_model_dir(data_dir) / fname]
    repo_cand = Path(__file__).resolve().parents[2] / ".bird_gallery_cache" / "models" / FOCUS_MODEL_SUBDIR / fname
    if repo_cand not in candidates:
        candidates.append(repo_cand)
    for cand in candidates:
        try:
            if cand.is_file() and cand.stat().st_size >= FOCUS_MIN_ONNX_BYTES:
                return cand
        except OSError:
            continue
    return None


def ensure_focus_model_downloaded(
    model_key: str = "yolo11s-seg",
    data_dir: str | Path | None = None,
    *,
    on_progress: Callable[[int, int], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> Path:
    existing = find_existing_focus_model(model_key, data_dir)
    if existing is not None:
        return existing

    spec = FOCUS_MODEL_CATALOG.get(model_key, FOCUS_MODEL_CATALOG["yolo11s-seg"])
    dest_dir = resolve_focus_model_dir(data_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / spec["filename"]
    part = dest.with_suffix(".onnx.part")

    urls = [spec["url"], spec["mirror_url"]]
    last_err: Exception | None = None
    for url in urls:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "BirdGalleryStudio/1.4"})
            from bird_gallery.net_ssl import urlopen_resilient

            with urlopen_resilient(req, timeout=60) as resp, part.open("wb") as fh:
                total_hdr = resp.headers.get("Content-Length")
                total = int(total_hdr) if total_hdr and total_hdr.isdigit() else 0
                done = 0
                last_emit = 0.0
                while True:
                    if should_cancel and should_cancel():
                        raise RuntimeError("已取消下载")
                    chunk = resp.read(262_144)
                    if not chunk:
                        break
                    fh.write(chunk)
                    done += len(chunk)
                    now = time.monotonic()
                    if on_progress and (now - last_emit >= 0.12 or (total and done >= total)):
                        on_progress(done, total)
                        last_emit = now
            if on_progress:
                on_progress(done, total or done)
            os.replace(part, dest)
            if dest.is_file() and dest.stat().st_size >= FOCUS_MIN_ONNX_BYTES:
                return dest
        except Exception as exc:
            part.unlink(missing_ok=True)
            last_err = exc
            if should_cancel and should_cancel():
                raise
    raise RuntimeError(f"无法下载对焦检测模型 {spec['filename']}：{last_err}")


@dataclass(slots=True)
class QuickExifInfo:
    camera_model: str = ""
    lens_model: str = ""
    iso: int | None = None
    shutter_speed: str = ""
    aperture: float | None = None
    focal_length_mm: float | None = None
    taken_at: str = ""


@dataclass(slots=True)
class BirdFocusTarget:
    """Single detected bird with normalized bbox, coarse silhouette polygon, and sharpness stats."""

    bbox_norm: tuple[float, float, float, float]  # (x1, y1, x2, y2) in [0, 1]
    detect_conf: float
    sharpness_score: float
    acutance_score: float
    energy_score: float
    noise_sigma: float
    motion_ratio: float
    crop_px_size: tuple[int, int]
    peak_patch_norm: tuple[float, float, float, float] | None = None
    contour_norm: list[tuple[float, float]] = field(default_factory=list)
    af_on_mask: bool | None = None
    af_on_bbox: bool | None = None
    af_edge_dist: float | None = None


@dataclass(slots=True)
class FocusEvalResult:
    """Ephemeral session-only dual-evidence focus evaluation result for one photo."""

    file_path: str
    file_name: str
    verdict: str  # "sharp" | "marginal" | "out_of_focus" | "no_bird" | "error"
    verdict_label: str
    reason: str
    overall_score: float
    bird_sharpness: float
    af_point_sharpness: float | None
    focus_stolen: bool
    af_status: str  # "hit_mask" | "hit_bbox" | "missed" | "stolen" | "no_af"
    af_info: FocusPointInfo | None
    exif: QuickExifInfo
    primary_bird: BirdFocusTarget | None
    all_birds: list[BirdFocusTarget] = field(default_factory=list)
    image_size: tuple[int, int] = (0, 0)
    pixel_source: str = "jpg_1to1"
    elapsed_ms: float = 0.0
    error_message: str = ""

    @property
    def compact_card_badge(self) -> str:
        """Compact label rendered inside Grid photo card frames."""
        if self.verdict == VERDICT_SHARP:
            return f"合焦 {self.bird_sharpness:.0f}"
        if self.verdict == VERDICT_MARGINAL:
            return f"临界 {self.bird_sharpness:.0f}"
        if self.verdict == VERDICT_OUT_OF_FOCUS:
            tag = "抢焦" if self.focus_stolen else "脱焦"
            return f"{tag} {self.bird_sharpness:.0f}"
        if self.verdict == VERDICT_NO_BIRD:
            return "未检出鸟"
        return "检测失败"


def bind_result_to_path(result: FocusEvalResult, target_path: str | Path) -> FocusEvalResult:
    """Create a lightweight bound copy of *result* for a paired sibling JPG/RAW path."""
    p = Path(target_path)
    if norm_photo_key(result.file_path) == norm_photo_key(p):
        return result
    return replace(result, file_path=str(p), file_name=p.name)


@dataclass(frozen=True, slots=True)
class PairedFocusJob:
    """One inference unit covering either a single photo or a same-folder JPG+RAW pair."""

    primary_path: str
    bound_paths: tuple[str, ...]
    af_fallback_path: str | None = None


def plan_paired_focus_jobs(
    file_paths: list[str],
    *,
    raw_mode: str = "fast",
) -> list[PairedFocusJob]:
    """Deduplicate same-folder, same-stem RAW + JPG pairs so inference runs ONCE and binds to both."""
    groups: dict[tuple[str, str], list[str]] = {}
    order: list[tuple[str, str]] = []
    seen_exact: set[str] = set()

    for raw_p in file_paths:
        nk = norm_photo_key(raw_p)
        if nk in seen_exact:
            continue
        seen_exact.add(nk)
        p = Path(raw_p)
        gkey = (norm_photo_key(p.parent), p.stem.lower())
        if gkey not in groups:
            groups[gkey] = []
            order.append(gkey)
        groups[gkey].append(raw_p)

    jobs: list[PairedFocusJob] = []
    for gkey in order:
        members = groups[gkey]
        if len(members) == 1:
            jobs.append(PairedFocusJob(primary_path=members[0], bound_paths=(members[0],), af_fallback_path=None))
            continue

        jpgs = [m for m in members if Path(m).suffix.lower() in IMAGE_EXTENSIONS]
        raws = [m for m in members if Path(m).suffix.lower() in RAW_EXTENSIONS]
        if raw_mode == "accurate" and raws:
            primary = raws[0]
            fallback = jpgs[0] if jpgs else None
        elif jpgs:
            primary = jpgs[0]
            fallback = raws[0] if raws else None
        else:
            primary = members[0]
            fallback = members[1] if len(members) > 1 else None

        jobs.append(
            PairedFocusJob(
                primary_path=primary,
                bound_paths=tuple(members),
                af_fallback_path=fallback,
            )
        )
    return jobs


def find_sibling_pair_paths(target_path: str | Path, candidate_paths: list[str] | None = None) -> tuple[list[str], str | None]:
    """Find same-stem JPG/RAW sibling(s) for single-photo evaluation inside Loupe."""
    p = Path(target_path)
    target_norm = norm_photo_key(p)
    parent_norm = norm_photo_key(p.parent)
    stem_l = p.stem.lower()
    bound: list[str] = [str(p)]
    seen = {target_norm}

    if candidate_paths:
        for cp in candidate_paths:
            cn = norm_photo_key(cp)
            if cn in seen:
                continue
            c = Path(cp)
            if norm_photo_key(c.parent) == parent_norm and c.stem.lower() == stem_l:
                bound.append(cp)
                seen.add(cn)
    elif p.parent.is_dir():
        try:
            for sib in p.parent.iterdir():
                if sib.is_file() and sib.stem.lower() == stem_l and sib.suffix.lower() in SUPPORTED_EXTENSIONS:
                    sn = norm_photo_key(sib)
                    if sn not in seen:
                        bound.append(str(sib))
                        seen.add(sn)
        except OSError:
            pass

    fallback = next((b for b in bound if norm_photo_key(b) != target_norm), None)
    return bound, fallback


def read_quick_exif(file_path: Path) -> QuickExifInfo:
    """Fast header-only EXIF extraction for ISO / shutter / aperture / camera model."""
    info = QuickExifInfo()
    try:
        import exifread

        with file_path.open("rb") as fh:
            tags = exifread.process_file(fh, details=False, stop_tag="EXIF FocalLengthIn35mmFilm")

        def _str(key: str) -> str:
            v = tags.get(key)
            return str(v).strip() if v is not None else ""

        def _float(key: str) -> float | None:
            v = tags.get(key)
            if v is None or not getattr(v, "values", None):
                return None
            val = v.values[0]
            try:
                return float(val.num) / float(val.den) if hasattr(val, "num") and val.den else float(val)
            except Exception:
                return None

        info.camera_model = _str("Image Model")
        info.lens_model = _str("EXIF LensModel")
        info.taken_at = _str("EXIF DateTimeOriginal") or _str("Image DateTime")

        iso_tag = tags.get("EXIF ISOSpeedRatings") or tags.get("EXIF PhotographicSensitivity")
        if iso_tag is not None:
            try:
                raw_v = iso_tag.values[0] if isinstance(iso_tag.values, (list, tuple)) else iso_tag.values
                info.iso = int(raw_v)
            except Exception:
                pass

        exp_tag = tags.get("EXIF ExposureTime")
        if exp_tag is not None:
            info.shutter_speed = str(exp_tag).strip()

        info.aperture = _float("EXIF FNumber")
        info.focal_length_mm = _float("EXIF FocalLength")
    except Exception:
        pass
    return info


def _apply_exif_orient_rgb(arr: np.ndarray, orientation: int) -> np.ndarray:
    if orientation == 3:
        return np.ascontiguousarray(np.rot90(arr, 2))
    if orientation == 6:
        return np.ascontiguousarray(np.rot90(arr, -1))
    if orientation == 8:
        return np.ascontiguousarray(np.rot90(arr, 1))
    if orientation == 2:
        return np.ascontiguousarray(np.fliplr(arr))
    if orientation == 4:
        return np.ascontiguousarray(np.flipud(arr))
    if orientation == 5:
        return np.ascontiguousarray(np.rot90(np.fliplr(arr), 1))
    if orientation == 7:
        return np.ascontiguousarray(np.rot90(np.fliplr(arr), -1))
    return arr


def _resize_rgb(arr: np.ndarray, new_w: int, new_h: int, *, downsample: bool = False) -> np.ndarray:
    resamp = Image.Resampling.BOX if downsample else Image.Resampling.BILINEAR
    return np.asarray(Image.fromarray(arr).resize((max(1, new_w), max(1, new_h)), resamp), dtype=np.uint8)


def _resize_mask_nearest(mask: np.ndarray, new_w: int, new_h: int) -> np.ndarray:
    return np.asarray(
        Image.fromarray(mask.astype(np.uint8)).resize((max(1, new_w), max(1, new_h)), Image.Resampling.NEAREST),
        dtype=np.uint8,
    )


def _gaussian_blur_f32(arr: np.ndarray, sigma: float) -> np.ndarray:
    """Fast separable 1D Gaussian filter in pure NumPy (zero cv2 dependency)."""
    if sigma <= 0.05:
        return arr.astype(np.float32, copy=False)
    radius = max(1, int(math.ceil(3.0 * sigma)))
    xs = np.arange(-radius, radius + 1, dtype=np.float32)
    k = np.exp(-0.5 * (xs / float(sigma)) ** 2)
    k /= float(np.sum(k))

    # Horizontal pass
    pad_x = np.pad(arr, ((0, 0), (radius, radius)), mode="edge")
    h, w = arr.shape
    tmp = np.zeros((h, w), dtype=np.float32)
    for idx, weight in enumerate(k):
        tmp += float(weight) * pad_x[:, idx : idx + w]

    # Vertical pass
    pad_y = np.pad(tmp, ((radius, radius), (0, 0)), mode="edge")
    out = np.zeros((h, w), dtype=np.float32)
    for idx, weight in enumerate(k):
        out += float(weight) * pad_y[idx : idx + h, :]
    return out


def _sobel_xy_f32(arr: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Exact 3x3 Sobel X & Y gradients (scaled by 0.25 to match cv2.Sobel * 0.25) in pure NumPy."""
    p = np.pad(arr, ((1, 1), (1, 1)), mode="edge")
    gx = (
        -p[:-2, :-2] + p[:-2, 2:]
        - 2.0 * p[1:-1, :-2] + 2.0 * p[1:-1, 2:]
        - p[2:, :-2] + p[2:, 2:]
    ) * 0.25
    gy = (
        -p[:-2, :-2] - 2.0 * p[:-2, 1:-1] - p[:-2, 2:]
        + p[2:, :-2] + 2.0 * p[2:, 1:-1] + p[2:, 2:]
    ) * 0.25
    return gx, gy


def _erode_mask_u8(mask: np.ndarray, radius: int) -> np.ndarray:
    """Fast separable box morphological erosion in pure NumPy."""
    if radius <= 0 or mask.size == 0:
        return mask
    h, w = mask.shape
    m = (mask > 0).astype(np.uint8)
    px = np.pad(m, ((0, 0), (radius, radius)), mode="constant", constant_values=0)
    tmp = np.ones((h, w), dtype=np.uint8)
    for i in range(radius * 2 + 1):
        tmp &= px[:, i : i + w]
    py = np.pad(tmp, ((radius, radius), (0, 0)), mode="constant", constant_values=0)
    out = np.ones((h, w), dtype=np.uint8)
    for i in range(radius * 2 + 1):
        out &= py[i : i + h, :]
    return out


def _load_rgb_for_eval(
    file_path: Path,
    *,
    raw_mode: str = "fast",
    orientation_hint: int = 1,
) -> tuple[np.ndarray, str]:
    """Load EXIF-oriented RGB numpy array using Pillow/rawpy (zero cv2 dependency)."""
    if not is_raw_file(file_path):
        with Image.open(file_path) as im:
            im = ImageOps.exif_transpose(im).convert("RGB")
            return np.asarray(im, dtype=np.uint8), "jpg_1to1"

    import rawpy

    if raw_mode == "fast":
        try:
            with rawpy.imread(str(file_path)) as raw:
                thumb = raw.extract_thumb()
            if thumb.format == rawpy.ThumbFormat.JPEG:
                with Image.open(io.BytesIO(thumb.data)) as im:
                    # Prefer embedded EXIF orientation if present; otherwise apply parent RAW orientation_hint
                    emb_orient = im.getexif().get(274, 1) if hasattr(im, "getexif") else 1
                    im = ImageOps.exif_transpose(im).convert("RGB")
                    arr = np.asarray(im, dtype=np.uint8)
                    if emb_orient == 1 and orientation_hint != 1:
                        arr = _apply_exif_orient_rgb(arr, orientation_hint)
                    if arr.shape[0] >= 480 and arr.shape[1] >= 480:
                        return arr, "raw_thumb"
            elif thumb.format == rawpy.ThumbFormat.BITMAP:
                arr = np.asarray(thumb.data, dtype=np.uint8)
                if arr.ndim == 3 and arr.shape[0] >= 480:
                    return _apply_exif_orient_rgb(arr[:, :, :3], orientation_hint), "raw_thumb"
        except Exception:
            pass

    with rawpy.imread(str(file_path)) as raw:
        rgb = raw.postprocess(
            half_size=True,
            use_camera_wb=True,
            no_auto_bright=True,
            output_bps=8,
            demosaic_algorithm=rawpy.DemosaicAlgorithm.LINEAR,
        )
    return np.ascontiguousarray(rgb, dtype=np.uint8), "raw_half"


def _sigmoid(x: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-np.clip(x, -30.0, 30.0)))


def _nms_xyxy(boxes: np.ndarray, scores: np.ndarray, iou_thresh: float = 0.45) -> list[int]:
    if len(boxes) == 0:
        return []
    x1, y1, x2, y2 = boxes[:, 0], boxes[:, 1], boxes[:, 2], boxes[:, 3]
    areas = np.maximum(0.0, x2 - x1) * np.maximum(0.0, y2 - y1)
    order = np.argsort(scores)[::-1]
    keep: list[int] = []
    while order.size > 0:
        i = int(order[0])
        keep.append(i)
        if order.size == 1:
            break
        rest = order[1:]
        xx1 = np.maximum(x1[i], x1[rest])
        yy1 = np.maximum(y1[i], y1[rest])
        xx2 = np.minimum(x2[i], x2[rest])
        yy2 = np.minimum(y2[i], y2[rest])
        inter = np.maximum(0.0, xx2 - xx1) * np.maximum(0.0, yy2 - yy1)
        union = areas[i] + areas[rest] - inter + 1e-6
        order = rest[(inter / union) <= iou_thresh]
    return keep


class YoloSegBirdDetector:
    """Fast local ONNX YOLO11-seg detector outputting bird bboxes + exact pixel masks."""

    def __init__(self, model_path: str | Path, *, conf_thresh: float = 0.22, iou_thresh: float = 0.45) -> None:
        import onnxruntime as ort

        self.model_path = Path(model_path)
        self.conf_thresh = float(conf_thresh)
        self.iou_thresh = float(iou_thresh)

        avail = set(ort.get_available_providers())
        providers = [
            p
            for p in ("CoreMLExecutionProvider", "DmlExecutionProvider", "CUDAExecutionProvider", "CPUExecutionProvider")
            if p in avail
        ] or ["CPUExecutionProvider"]

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = max(1, min(6, os.cpu_count() or 4))
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL

        self._session = ort.InferenceSession(str(self.model_path), sess_options=opts, providers=providers)
        inp = self._session.get_inputs()[0]
        self._input_name = inp.name
        shape = inp.shape
        self.in_h = int(shape[2]) if isinstance(shape[2], int) else 480
        self.in_w = int(shape[3]) if isinstance(shape[3], int) else 640
        self.provider = self._session.get_providers()[0]

    def detect(self, rgb: np.ndarray) -> list[tuple[tuple[float, float, float, float], float, np.ndarray]]:
        img_h, img_w = rgb.shape[:2]
        if img_h < 16 or img_w < 16:
            return []

        scale = min(self.in_w / float(img_w), self.in_h / float(img_h))
        new_w = max(1, int(round(img_w * scale)))
        new_h = max(1, int(round(img_h * scale)))
        resized = _resize_rgb(rgb, new_w, new_h, downsample=False)

        pad_x = (self.in_w - new_w) // 2
        pad_y = (self.in_h - new_h) // 2
        canvas = np.full((self.in_h, self.in_w, 3), 114, dtype=np.uint8)
        canvas[pad_y : pad_y + new_h, pad_x : pad_x + new_w] = resized

        blob = np.ascontiguousarray(canvas.transpose(2, 0, 1)[None, :, :, :], dtype=np.float32) * (1.0 / 255.0)
        outputs = self._session.run(None, {self._input_name: blob})

        pred = outputs[0][0]
        protos = outputs[1][0] if len(outputs) > 1 else None
        if pred.shape[0] < 84:
            return []

        bird_scores = pred[4 + COCO_BIRD_CLASS_ID, :]
        keep_mask = bird_scores >= self.conf_thresh
        if not np.any(keep_mask):
            return []

        sel = pred[:, keep_mask]
        scores = bird_scores[keep_mask]
        cx, cy, bw, bh = sel[0], sel[1], sel[2], sel[3]
        boxes_in = np.stack([cx - bw * 0.5, cy - bh * 0.5, cx + bw * 0.5, cy + bh * 0.5], axis=1)

        keep_idx = _nms_xyxy(boxes_in, scores, iou_thresh=self.iou_thresh)
        if not keep_idx:
            return []

        results: list[tuple[tuple[float, float, float, float], float, np.ndarray]] = []
        mh, mw = (protos.shape[1], protos.shape[2]) if protos is not None else (0, 0)
        protos_flat = protos.reshape(protos.shape[0], -1) if protos is not None else None
        scale_mx = mw / float(self.in_w) if mw else 0.0
        scale_my = mh / float(self.in_h) if mh else 0.0

        pm_x1 = max(0, int(round(pad_x * scale_mx)))
        pm_y1 = max(0, int(round(pad_y * scale_my)))
        pm_x2 = min(mw, max(pm_x1 + 1, int(round((pad_x + new_w) * scale_mx))))
        pm_y2 = min(mh, max(pm_y1 + 1, int(round((pad_y + new_h) * scale_my))))

        for ki in keep_idx[:8]:
            bx1, by1, bx2, by2 = boxes_in[ki]
            nx1 = max(0.0, min(1.0, (float(bx1) - pad_x) / float(new_w)))
            ny1 = max(0.0, min(1.0, (float(by1) - pad_y) / float(new_h)))
            nx2 = max(0.0, min(1.0, (float(bx2) - pad_x) / float(new_w)))
            ny2 = max(0.0, min(1.0, (float(by2) - pad_y) / float(new_h)))
            if (nx2 - nx1) < 0.012 or (ny2 - ny1) < 0.012:
                continue

            mask_unpadded = np.zeros((pm_y2 - pm_y1, pm_x2 - pm_x1), dtype=np.uint8)
            if protos_flat is not None and sel.shape[0] >= 84 + protos.shape[0]:
                coeffs = sel[84 : 84 + protos.shape[0], ki]
                prob = _sigmoid((coeffs @ protos_flat).reshape(mh, mw))
                mx1 = max(0, min(mw - 1, int(math.floor(bx1 * scale_mx))))
                my1 = max(0, min(mh - 1, int(math.floor(by1 * scale_my))))
                mx2 = max(mx1 + 1, min(mw, int(math.ceil(bx2 * scale_mx))))
                my2 = max(my1 + 1, min(mh, int(math.ceil(by2 * scale_my))))
                full_bin = np.zeros((mh, mw), dtype=np.uint8)
                full_bin[my1:my2, mx1:mx2] = (prob[my1:my2, mx1:mx2] > 0.5).astype(np.uint8)
                mask_unpadded = full_bin[pm_y1:pm_y2, pm_x1:pm_x2]

            results.append(((nx1, ny1, nx2, ny2), float(scores[ki]), mask_unpadded))

        return results


def _estimate_noise_sigma(gray: np.ndarray, mask: np.ndarray | None = None) -> float:
    if gray.shape[0] < 8 or gray.shape[1] < 8:
        return 1.0
    p = np.pad(gray, ((1, 1), (1, 1)), mode="edge")
    # Exact 3x3 Immerkaer high-pass kernel [[1, -2, 1], [-2, 4, -2], [1, -2, 1]]
    resp = np.abs(
        p[:-2, :-2] - 2.0 * p[:-2, 1:-1] + p[:-2, 2:]
        - 2.0 * p[1:-1, :-2] + 4.0 * p[1:-1, 1:-1] - 2.0 * p[1:-1, 2:]
        + p[2:, :-2] - 2.0 * p[2:, 1:-1] + p[2:, 2:]
    )
    if mask is not None and mask.shape == gray.shape:
        vals = resp[mask > 0]
        if vals.size < 32:
            vals = resp.reshape(-1)
    else:
        vals = resp.reshape(-1)
    sigma = float(np.median(vals)) * 1.4826 / 6.0
    return max(0.3, min(25.0, sigma))


def _measure_region_sharpness(
    rgb_crop: np.ndarray,
    mask_crop: np.ndarray | None,
    *,
    iso: int | None = None,
    pixel_scale_hint: float = 1.0,
) -> tuple[float, float, float, float, float, tuple[float, float, float, float] | None]:
    """Structure-Tensor Coherent Edge-Slope Ratio sharpness inside eroded bird mask (pure NumPy)."""
    h, w = rgb_crop.shape[:2]
    if h < 12 or w < 12:
        return 0.0, 0.0, 0.0, 0.0, 1.0, None

    max_work_edge = 1400
    long_e = max(h, w)
    if long_e > max_work_edge:
        sc = max_work_edge / float(long_e)
        nw, nh = max(16, int(round(w * sc))), max(16, int(round(h * sc)))
        rgb_work = _resize_rgb(rgb_crop, nw, nh, downsample=True)
        mask_work = _resize_mask_nearest(mask_crop, nw, nh) if mask_crop is not None else None
    else:
        rgb_work = rgb_crop
        mask_work = mask_crop

    wh, ww = rgb_work.shape[:2]
    gray = (
        rgb_work[:, :, 0].astype(np.float32) * 0.299
        + rgb_work[:, :, 1].astype(np.float32) * 0.587
        + rgb_work[:, :, 2].astype(np.float32) * 0.114
    )

    if mask_work is not None and np.count_nonzero(mask_work) >= max(48, int(wh * ww * 0.05)):
        erode_r = max(1, min(8, int(round(min(wh, ww) * 0.04))))
        eroded = _erode_mask_u8(mask_work, erode_r)
        eval_mask = eroded if np.count_nonzero(eroded) >= max(48, int(np.count_nonzero(mask_work) * 0.25)) else mask_work
    else:
        eval_mask = np.zeros((wh, ww), dtype=np.uint8)
        y0, y1 = int(wh * 0.12), max(int(wh * 0.88), int(wh * 0.12) + 4)
        x0, x1 = int(ww * 0.12), max(int(ww * 0.88), int(ww * 0.12) + 4)
        eval_mask[y0:y1, x0:x1] = 1

    sigma_est = _estimate_noise_sigma(gray, eval_mask)
    eff_iso = int(iso) if iso is not None else 400
    f_sig = 0.50 if eff_iso < 2000 else (0.85 if eff_iso < 6400 else 1.10)

    y_fine = _gaussian_blur_f32(gray, f_sig)
    y_med = _gaussian_blur_f32(gray, 2.50)

    gxf, gyf = _sobel_xy_f32(y_fine)
    gf = np.sqrt(gxf * gxf + gyf * gyf)

    gxm, gym = _sobel_xy_f32(y_med)
    gm = np.sqrt(gxm * gxm + gym * gym)

    jxx = _gaussian_blur_f32(gxf * gxf, 1.8)
    jyy = _gaussian_blur_f32(gyf * gyf, 1.8)
    jxy = _gaussian_blur_f32(gxf * gyf, 1.8)
    tr = jxx + jyy + 1e-5
    diff = np.sqrt(np.maximum(0.0, (jxx - jyy) ** 2 + 4.0 * jxy * jxy))
    coh = np.clip(diff / tr, 0.0, 1.0)
    gf_coh = np.maximum(0.0, gf * (coh ** 1.4) - sigma_est * 0.70)

    lo_m, hi_m = math.log1p(7.0), math.log1p(55.0)

    def _score_values(
        p_gm: np.ndarray, p_gfc: np.ndarray, p_gx: np.ndarray, p_gy: np.ndarray
    ) -> tuple[float, float, float, float] | None:
        edge_thr = max(3.5 + sigma_est * 0.9, float(np.percentile(p_gm, 78)))
        edges = p_gm >= edge_thr
        if np.count_nonzero(edges) < 10:
            return None
        ratios = p_gfc[edges] / (p_gm[edges] + 1.2)
        slope_q75 = float(np.percentile(ratios, 75))
        mag_q85 = float(np.percentile(p_gfc[edges], 85))

        slope_s = min(100.0, max(0.0, (slope_q75 - 1.05) / 0.95 * 100.0))
        mag_s = min(100.0, max(0.0, (math.log1p(mag_q85) - lo_m) / (hi_m - lo_m) * 100.0))
        comb_s = 0.0 if (slope_s <= 0.5 or mag_s <= 0.5) else (slope_s ** 0.58) * (mag_s ** 0.42)

        ax = float(np.mean(np.abs(p_gx[edges]))) + 1e-4
        ay = float(np.mean(np.abs(p_gy[edges]))) + 1e-4
        isotropy = min(ax, ay) / max(ax, ay)
        if isotropy < 0.36 and slope_s < 65.0:
            comb_s *= 0.86
        return comb_s, slope_s, mag_s, isotropy

    grid_n = 4 if min(wh, ww) >= 120 else (3 if min(wh, ww) >= 64 else 2)
    step_y = max(16, wh // grid_n)
    step_x = max(16, ww // grid_n)

    patch_stats: list[tuple[float, float, float, float, tuple[float, float, float, float]]] = []
    for cov_thr in (0.48, 0.30):
        for py in range(0, max(1, wh - step_y // 2), max(10, step_y // 2)):
            py2 = min(wh, py + step_y)
            if py2 - py < 12:
                continue
            for px in range(0, max(1, ww - step_x // 2), max(10, step_x // 2)):
                px2 = min(ww, px + step_x)
                if px2 - px < 12:
                    continue
                pm = eval_mask[py:py2, px:px2] > 0
                if float(np.count_nonzero(pm)) / float(pm.size) < cov_thr:
                    continue
                scored = _score_values(
                    gm[py:py2, px:px2][pm],
                    gf_coh[py:py2, px:px2][pm],
                    gxf[py:py2, px:px2][pm],
                    gyf[py:py2, px:px2][pm],
                )
                if scored is None:
                    continue
                comb_p, slope_p, mag_p, iso_p = scored
                rel_box = (px / float(ww), py / float(wh), px2 / float(ww), py2 / float(wh))
                patch_stats.append((comb_p, slope_p, mag_p, iso_p, rel_box))
        if patch_stats:
            break

    if not patch_stats:
        sel = eval_mask > 0
        if np.count_nonzero(sel) < 16:
            return 0.0, 0.0, 0.0, round(sigma_est, 2), 1.0, None
        scored = _score_values(gm[sel], gf_coh[sel], gxf[sel], gyf[sel])
        if scored is None:
            return 0.0, 0.0, 0.0, round(sigma_est, 2), 1.0, (0.15, 0.15, 0.85, 0.85)
        comb, acut, ener, iso_m = scored
        return round(comb, 1), round(acut, 1), round(ener, 1), round(sigma_est, 2), round(iso_m, 2), (0.15, 0.15, 0.85, 0.85)

    patch_stats.sort(key=lambda t: t[0], reverse=True)
    top_k = max(1, min(3, int(math.ceil(len(patch_stats) * 0.20))))
    top = patch_stats[:top_k]

    weights = [1.0 / (1.0 + 0.30 * idx) for idx in range(len(top))]
    w_sum = sum(weights)
    comb = sum(t[0] * w for t, w in zip(top, weights)) / w_sum
    acut = sum(t[1] * w for t, w in zip(top, weights)) / w_sum
    ener = sum(t[2] * w for t, w in zip(top, weights)) / w_sum
    iso_m = sum(t[3] * w for t, w in zip(top, weights)) / w_sum

    if pixel_scale_hint < 0.85:
        comb *= 0.90

    return (
        round(min(100.0, max(0.0, comb)), 1),
        round(min(100.0, max(0.0, acut)), 1),
        round(min(100.0, max(0.0, ener)), 1),
        round(sigma_est, 2),
        round(iso_m, 2),
        top[0][4],
    )


def _rdp_simplify(pts: list[tuple[float, float]], eps: float) -> list[tuple[float, float]]:
    if len(pts) <= 4:
        return pts
    sx, sy = pts[0]
    ex, ey = pts[-1]
    dx, dy = ex - sx, ey - sy
    denom = math.hypot(dx, dy)
    max_d = -1.0
    max_i = 0
    for i in range(1, len(pts) - 1):
        px, py = pts[i]
        d = abs(dy * px - dx * py + ex * sy - ey * sx) / denom if denom > 1e-6 else math.hypot(px - sx, py - sy)
        if d > max_d:
            max_d = d
            max_i = i
    if max_d > eps:
        left = _rdp_simplify(pts[: max_i + 1], eps)
        right = _rdp_simplify(pts[max_i:], eps)
        return left[:-1] + right
    return [pts[0], pts[-1]]


def _extract_contour_norm(mask_unpadded: np.ndarray) -> list[tuple[float, float]]:
    """Pure-Python/NumPy Moore-neighbor outer contour tracer + RDP polygon simplification."""
    if mask_unpadded.size == 0 or np.count_nonzero(mask_unpadded) == 0:
        return []
    mh, mw = mask_unpadded.shape[:2]
    # Keep contour tracing ultra-fast even on 360px masks
    if mw > 180:
        tw = 160
        th = max(40, int(round(tw * mh / float(mw))))
        m_small = _resize_mask_nearest(mask_unpadded, tw, th)
        mh, mw = th, tw
    else:
        m_small = mask_unpadded

    # Pad by 1px border of zeros so Moore tracing never hits array bounds
    grid = np.pad((m_small > 0).astype(np.uint8), ((1, 1), (1, 1)), mode="constant", constant_values=0)
    ys, xs = np.nonzero(grid)
    if ys.size == 0:
        return []

    # Find top-most, left-most foreground pixel (guaranteed on outer boundary)
    sy, sx = int(ys[0]), int(xs[0])
    # 8-neighbor clockwise offsets starting from West (backtrack direction when entering from left)
    nbrs = [(-1, 0), (-1, -1), (0, -1), (1, -1), (1, 0), (1, 1), (0, 1), (-1, 1)]
    cy, cx = sy, sx
    enter_dir = 0  # came from West
    boundary: list[tuple[float, float]] = [(cx - 1.0, cy - 1.0)]
    max_steps = (mw + mh) * 6

    for _ in range(max_steps):
        found = False
        for k in range(8):
            d_idx = (enter_dir + k) % 8
            dx, dy = nbrs[d_idx]
            nx, ny = cx + dx, cy + dy
            if grid[ny, nx]:
                cx, cy = nx, ny
                boundary.append((cx - 1.0, cy - 1.0))
                # Next search starts clockwise from the pixel before the one we came from
                enter_dir = (d_idx + 5) % 8
                found = True
                break
        if not found or (cx == sx and cy == sy and len(boundary) > 3):
            break

    if len(boundary) < 3:
        return []
    # Simplify closed polygon via Ramer-Douglas-Peucker
    mid = len(boundary) // 2
    simp = _rdp_simplify(boundary[: mid + 1], 1.4)[:-1] + _rdp_simplify(boundary[mid:], 1.4)[:-1]
    if len(simp) < 3:
        simp = boundary[:: max(1, len(boundary) // 24)]
    return [(max(0.0, min(1.0, x / float(mw))), max(0.0, min(1.0, y / float(mh)))) for x, y in simp]


def _check_af_hit(
    af_box: FocusBox,
    bbox_norm: tuple[float, float, float, float],
    mask_unpadded: np.ndarray,
) -> tuple[bool, bool, float]:
    x1, y1, x2, y2 = bbox_norm
    fx1 = max(0.0, af_box.nx - af_box.nw * 0.5)
    fy1 = max(0.0, af_box.ny - af_box.nh * 0.5)
    fx2 = min(1.0, af_box.nx + af_box.nw * 0.5)
    fy2 = min(1.0, af_box.ny + af_box.nh * 0.5)

    tol = 0.015
    on_bbox = (fx2 >= x1 - tol) and (fx1 <= x2 + tol) and (fy2 >= y1 - tol) and (fy1 <= y2 + tol)

    on_mask = False
    dist_norm = 0.0
    if mask_unpadded.size > 0 and np.count_nonzero(mask_unpadded) > 0:
        mh, mw = mask_unpadded.shape[:2]
        pad_px = max(1, int(round(mw * 0.008)))
        mx1 = max(0, min(mw - 1, int(math.floor(fx1 * mw)) - pad_px))
        my1 = max(0, min(mh - 1, int(math.floor(fy1 * mh)) - pad_px))
        mx2 = max(mx1 + 1, min(mw, int(math.ceil(fx2 * mw)) + pad_px))
        my2 = max(my1 + 1, min(mh, int(math.ceil(fy2 * mh)) + pad_px))
        on_mask = bool(np.any(mask_unpadded[my1:my2, mx1:mx2] > 0))
        if not on_mask:
            ys, xs = np.nonzero(mask_unpadded)
            dx = (xs - af_box.nx * mw) / float(mw)
            dy = (ys - af_box.ny * mh) / float(mh)
            dist_norm = float(np.sqrt(np.min(dx * dx + dy * dy)))
    else:
        on_mask = on_bbox
        if not on_bbox:
            dx = max(0.0, x1 - af_box.nx, af_box.nx - x2)
            dy = max(0.0, y1 - af_box.ny, af_box.ny - y2)
            dist_norm = math.hypot(dx, dy)

    return on_mask, on_bbox, round(dist_norm, 4)


def classify_focus_verdict(
    *,
    s_bird: float,
    af_status: str,
    focus_stolen: bool,
    af_point_sharp: float | None,
    motion_ratio: float,
    af_edge_dist: float | None,
    sharp_threshold: float = 60.0,
    blur_threshold: float = 45.0,
) -> tuple[str, str, str, float]:
    """Dual-evidence decision matrix (instant O(1) re-classification when thresholds change)."""
    s_thr = float(sharp_threshold)
    b_thr = min(s_thr - 4.0, float(blur_threshold))

    if s_bird >= s_thr:
        verdict = VERDICT_SHARP
        if af_status == "hit_mask":
            verdict_label = "确认合焦"
            reason = f"双依据一致：鸟体清晰 ({s_bird:.1f}) 且对焦点精准落在鸟体轮廓内"
        elif af_status == "hit_bbox":
            verdict_label = "合焦"
            reason = f"鸟体清晰 ({s_bird:.1f})，对焦点落在鸟体边缘区域"
        elif af_status == "no_af":
            verdict_label = "合焦"
            reason = f"鸟体像素清晰 ({s_bird:.1f})（无对焦点 EXIF，以鸟体 1:1 锐度判定）"
        else:
            verdict_label = "合焦（重构图）"
            reason = f"鸟体实际清晰 ({s_bird:.1f})，对焦点位于鸟体外（疑似先对焦后平移构图）"
        overall = min(100.0, s_bird + (4.0 if af_status == "hit_mask" else 0.0))
    elif s_bird >= b_thr:
        if focus_stolen and af_point_sharp is not None:
            verdict = VERDICT_OUT_OF_FOCUS
            verdict_label = "跑焦（被抢焦）"
            reason = f"对焦点落在鸟体外，焦点处锐度 ({af_point_sharp:.1f}) 明显高于鸟体 ({s_bird:.1f})（树枝/背景抢焦）"
            overall = max(0.0, s_bird - 12.0)
        else:
            verdict = VERDICT_MARGINAL
            verdict_label = "临界 / 略柔"
            if af_status == "hit_mask":
                if motion_ratio < 0.42:
                    reason = f"对焦点命中鸟体但锐度偏柔 ({s_bird:.1f})，检测到方向模糊（疑似快门偏慢/抖动）"
                else:
                    reason = f"对焦点命中鸟体，但细节处于临界区 ({s_bird:.1f})，建议放大确认"
            elif af_status == "no_af":
                reason = f"鸟体锐度处于临界区 ({s_bird:.1f})，无对焦点元数据，建议放大确认"
            else:
                reason = f"鸟体锐度偏柔 ({s_bird:.1f}) 且对焦点偏离鸟体（偏移 {af_edge_dist or 0:.1%}）"
            overall = s_bird
    else:
        verdict = VERDICT_OUT_OF_FOCUS
        if focus_stolen and af_point_sharp is not None:
            verdict_label = "跑焦（被抢焦）"
            reason = f"鸟体模糊 ({s_bird:.1f}) 且对焦点落于鸟体外、焦点处锐度 {af_point_sharp:.1f}（树枝/背景抢焦）"
        elif af_status == "hit_mask":
            verdict_label = "脱焦 / 抖动糊"
            if motion_ratio < 0.42:
                reason = f"对焦点在鸟体上但鸟体明显糊 ({s_bird:.1f})，疑似快门过慢或追焦抖动"
            else:
                reason = f"对焦点虽命中鸟体，但鸟体实拍模糊 ({s_bird:.1f})（追焦滞后或微失焦）"
        else:
            verdict_label = "脱焦 / 跑焦"
            reason = f"鸟体明显模糊 ({s_bird:.1f})" + (" 且对焦点脱靶" if af_status in ("missed", "hit_bbox") else "")
        overall = max(0.0, s_bird - (8.0 if focus_stolen else 0.0))

    return verdict, verdict_label, reason, round(overall, 1)


def reclassify_result(res: FocusEvalResult, *, sharp_threshold: float, blur_threshold: float) -> None:
    if res.primary_bird is None or res.verdict in (VERDICT_NO_BIRD, VERDICT_ERROR):
        return
    if res.af_status in ("stolen", "hit_bbox", "missed") and res.af_point_sharpness is not None:
        new_stolen = bool(
            res.af_point_sharpness >= max(44.0, float(blur_threshold) + 8.0)
            and (res.af_point_sharpness - res.bird_sharpness) >= 11.0
        )
        res.focus_stolen = new_stolen
        res.af_status = "stolen" if new_stolen else ("hit_bbox" if res.primary_bird.af_on_bbox else "missed")
    v, lbl, reason, ov = classify_focus_verdict(
        s_bird=res.bird_sharpness,
        af_status=res.af_status,
        focus_stolen=res.focus_stolen,
        af_point_sharp=res.af_point_sharpness,
        motion_ratio=res.primary_bird.motion_ratio,
        af_edge_dist=res.primary_bird.af_edge_dist,
        sharp_threshold=sharp_threshold,
        blur_threshold=blur_threshold,
    )
    res.verdict = v
    res.verdict_label = lbl
    res.reason = reason
    res.overall_score = ov


class FocusDetectionEngine:
    """Thread-safe per-session evaluator for Grid batch detection and Loupe single-photo checks."""

    def __init__(
        self,
        model_key: str = "yolo11s-seg",
        *,
        data_dir: str | Path | None = None,
        sharp_threshold: float = 60.0,
        blur_threshold: float = 45.0,
        raw_mode: str = "fast",
    ) -> None:
        self.model_key = model_key if model_key in FOCUS_MODEL_CATALOG else "yolo11s-seg"
        self.data_dir = data_dir
        self.sharp_threshold = float(sharp_threshold)
        self.blur_threshold = float(blur_threshold)
        self.raw_mode = raw_mode
        self._detector: YoloSegBirdDetector | None = None
        self._loaded_model_key: str = ""

    def ensure_detector(
        self,
        *,
        on_progress: Callable[[int, int], None] | None = None,
        should_cancel: Callable[[], bool] | None = None,
    ) -> YoloSegBirdDetector:
        if self._detector is not None and self._loaded_model_key == self.model_key:
            return self._detector
        model_path = ensure_focus_model_downloaded(
            self.model_key,
            self.data_dir,
            on_progress=on_progress,
            should_cancel=should_cancel,
        )
        self._detector = YoloSegBirdDetector(model_path, conf_thresh=0.22)
        self._loaded_model_key = self.model_key
        return self._detector

    def evaluate_photo(
        self,
        file_path: str | Path,
        *,
        af_fallback_path: str | Path | None = None,
        raw_mode: str | None = None,
        sharp_threshold: float | None = None,
        blur_threshold: float | None = None,
    ) -> FocusEvalResult:
        t0 = time.perf_counter()
        p = Path(file_path)
        eff_raw_mode = raw_mode or self.raw_mode
        s_thr = self.sharp_threshold if sharp_threshold is None else float(sharp_threshold)
        b_thr = self.blur_threshold if blur_threshold is None else float(blur_threshold)

        exif = read_quick_exif(p)
        af_info = extract_focus_points(p)
        if af_info is None and af_fallback_path is not None:
            af_info = extract_focus_points(af_fallback_path)

        primary_af: FocusBox | None = None
        if af_info and af_info.boxes:
            primary_af = next((b for b in af_info.boxes if b.primary), af_info.boxes[0])

        try:
            orient = af_info.orientation if af_info is not None else 1
            rgb, px_source = _load_rgb_for_eval(p, raw_mode=eff_raw_mode, orientation_hint=orient)
        except Exception as exc:
            return FocusEvalResult(
                file_path=str(p),
                file_name=p.name,
                verdict=VERDICT_ERROR,
                verdict_label="读取失败",
                reason=str(exc),
                overall_score=0.0,
                bird_sharpness=0.0,
                af_point_sharpness=None,
                focus_stolen=False,
                af_status="no_af" if primary_af is None else "missed",
                af_info=af_info,
                exif=exif,
                primary_bird=None,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
                error_message=str(exc),
            )

        img_h, img_w = rgb.shape[:2]
        detector = self.ensure_detector()
        raw_dets = detector.detect(rgb)

        # Stage 1B: AF-Guided 2.2x zoomed crop fallback for distant/occluded birds
        if not raw_dets and primary_af is not None and img_w >= 800 and img_h >= 600:
            win_frac = 0.45
            rw = max(320, int(round(img_w * win_frac)))
            rh = max(240, int(round(img_h * win_frac)))
            zx1 = max(0, min(img_w - rw, int(round(primary_af.nx * img_w - rw * 0.5))))
            zy1 = max(0, min(img_h - rh, int(round(primary_af.ny * img_h - rh * 0.5))))
            zoom_dets = detector.detect(rgb[zy1 : zy1 + rh, zx1 : zx1 + rw])
            if zoom_dets:
                mapped: list[tuple[tuple[float, float, float, float], float, np.ndarray]] = []
                full_mw = 360
                full_mh = max(120, int(round(full_mw * img_h / float(img_w))))
                px1 = max(0, min(full_mw - 1, int(round(zx1 / float(img_w) * full_mw))))
                py1 = max(0, min(full_mh - 1, int(round(zy1 / float(img_h) * full_mh))))
                px2 = max(px1 + 1, min(full_mw, int(round((zx1 + rw) / float(img_w) * full_mw))))
                py2 = max(py1 + 1, min(full_mh, int(round((zy1 + rh) / float(img_h) * full_mh))))
                for (bx1, by1, bx2, by2), conf, zmask in zoom_dets:
                    fnx1 = (zx1 + bx1 * rw) / float(img_w)
                    fny1 = (zy1 + by1 * rh) / float(img_h)
                    fnx2 = (zx1 + bx2 * rw) / float(img_w)
                    fny2 = (zy1 + by2 * rh) / float(img_h)
                    full_mask = np.zeros((full_mh, full_mw), dtype=np.uint8)
                    if zmask.size > 0 and np.count_nonzero(zmask) > 0:
                        full_mask[py1:py2, px1:px2] = _resize_mask_nearest(zmask, px2 - px1, py2 - py1)
                    mapped.append(((fnx1, fny1, fnx2, fny2), conf, full_mask))
                raw_dets = mapped

        if not raw_dets:
            return FocusEvalResult(
                file_path=str(p),
                file_name=p.name,
                verdict=VERDICT_NO_BIRD,
                verdict_label="未检出鸟体",
                reason="画面中未识别到明确鸟主体（可能鸟体过小或遮挡严重）",
                overall_score=0.0,
                bird_sharpness=0.0,
                af_point_sharpness=None,
                focus_stolen=False,
                af_status="no_af" if primary_af is None else "missed",
                af_info=af_info,
                exif=exif,
                primary_bird=None,
                image_size=(img_w, img_h),
                pixel_source=px_source,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        scale_hint = 0.72 if px_source == "raw_thumb" and max(img_w, img_h) < 2200 else 1.0
        birds: list[BirdFocusTarget] = []

        for bbox_norm, conf, mask_unpadded in raw_dets:
            nx1, ny1, nx2, ny2 = bbox_norm
            x1 = max(0, min(img_w - 1, int(math.floor(nx1 * img_w))))
            y1 = max(0, min(img_h - 1, int(math.floor(ny1 * img_h))))
            x2 = max(x1 + 1, min(img_w, int(math.ceil(nx2 * img_w))))
            y2 = max(y1 + 1, min(img_h, int(math.ceil(ny2 * img_h))))
            crop_rgb = rgb[y1:y2, x1:x2]
            ch, cw = crop_rgb.shape[:2]

            mask_crop: np.ndarray | None = None
            if mask_unpadded.size > 0 and np.count_nonzero(mask_unpadded) > 0:
                mh, mw = mask_unpadded.shape[:2]
                mx1 = max(0, min(mw - 1, int(math.floor(nx1 * mw))))
                my1 = max(0, min(mh - 1, int(math.floor(ny1 * mh))))
                mx2 = max(mx1 + 1, min(mw, int(math.ceil(nx2 * mw))))
                my2 = max(my1 + 1, min(mh, int(math.ceil(ny2 * mh))))
                sub_m = mask_unpadded[my1:my2, mx1:mx2]
                if sub_m.size > 0 and np.count_nonzero(sub_m) > 0:
                    mask_crop = _resize_mask_nearest(sub_m, cw, ch)

            comb, acut, ener, sig_n, mot_r, rel_peak = _measure_region_sharpness(
                crop_rgb, mask_crop, iso=exif.iso, pixel_scale_hint=scale_hint
            )
            peak_norm: tuple[float, float, float, float] | None = None
            if rel_peak is not None:
                rx1, ry1, rx2, ry2 = rel_peak
                bw_n, bh_n = (nx2 - nx1), (ny2 - ny1)
                peak_norm = (nx1 + rx1 * bw_n, ny1 + ry1 * bh_n, nx1 + rx2 * bw_n, ny1 + ry2 * bh_n)

            af_on_mask = af_on_bbox = af_dist = None
            if primary_af is not None:
                af_on_mask, af_on_bbox, af_dist = _check_af_hit(primary_af, bbox_norm, mask_unpadded)

            birds.append(
                BirdFocusTarget(
                    bbox_norm=bbox_norm,
                    detect_conf=round(conf, 3),
                    sharpness_score=comb,
                    acutance_score=acut,
                    energy_score=ener,
                    noise_sigma=sig_n,
                    motion_ratio=mot_r,
                    crop_px_size=(cw, ch),
                    peak_patch_norm=peak_norm,
                    contour_norm=_extract_contour_norm(mask_unpadded),
                    af_on_mask=af_on_mask,
                    af_on_bbox=af_on_bbox,
                    af_edge_dist=af_dist,
                )
            )

        def _target_rank(t: BirdFocusTarget) -> tuple[int, float]:
            hit_pri = 2 if t.af_on_mask else (1 if t.af_on_bbox else 0)
            area = (t.bbox_norm[2] - t.bbox_norm[0]) * (t.bbox_norm[3] - t.bbox_norm[1])
            return (hit_pri, t.detect_conf * (0.4 + min(1.0, math.sqrt(area) * 2.5)) + t.sharpness_score * 0.005)

        primary = birds[max(range(len(birds)), key=lambda i: _target_rank(birds[i]))]

        af_point_sharp: float | None = None
        focus_stolen = False
        if primary_af is None:
            af_status = "no_af"
        elif primary.af_on_mask:
            af_status = "hit_mask"
        else:
            half_w = max(0.035, primary_af.nw * 0.8)
            half_h = max(0.035, primary_af.nh * 0.8)
            ax1 = max(0, min(img_w - 16, int(round((primary_af.nx - half_w) * img_w))))
            ay1 = max(0, min(img_h - 16, int(round((primary_af.ny - half_h) * img_h))))
            ax2 = max(ax1 + 16, min(img_w, int(round((primary_af.nx + half_w) * img_w))))
            ay2 = max(ay1 + 16, min(img_h, int(round((primary_af.ny + half_h) * img_h))))
            af_s, _, _, _, _, _ = _measure_region_sharpness(
                rgb[ay1:ay2, ax1:ax2], None, iso=exif.iso, pixel_scale_hint=scale_hint
            )
            af_point_sharp = af_s
            if af_s >= max(44.0, b_thr + 8.0) and (af_s - primary.sharpness_score) >= 11.0:
                focus_stolen = True
                af_status = "stolen"
            elif primary.af_on_bbox:
                af_status = "hit_bbox"
            else:
                af_status = "missed"

        verdict, verdict_label, reason, overall = classify_focus_verdict(
            s_bird=primary.sharpness_score,
            af_status=af_status,
            focus_stolen=focus_stolen,
            af_point_sharp=af_point_sharp,
            motion_ratio=primary.motion_ratio,
            af_edge_dist=primary.af_edge_dist,
            sharp_threshold=s_thr,
            blur_threshold=b_thr,
        )

        return FocusEvalResult(
            file_path=str(p),
            file_name=p.name,
            verdict=verdict,
            verdict_label=verdict_label,
            reason=reason,
            overall_score=overall,
            bird_sharpness=primary.sharpness_score,
            af_point_sharpness=af_point_sharp,
            focus_stolen=focus_stolen,
            af_status=af_status,
            af_info=af_info,
            exif=exif,
            primary_bird=primary,
            all_birds=birds,
            image_size=(img_w, img_h),
            pixel_source=px_source,
            elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 1),
        )
