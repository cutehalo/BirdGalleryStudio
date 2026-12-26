"""Standalone Dual-Evidence Bird Focus Detection Engine (Demo Prototype).

Pipeline:
1. Lightweight ONNX YOLO11-seg (`yolo11n-seg.onnx` / `yolo11s-seg.onnx`) detects birds (COCO class 14)
   and outputs pixel-accurate bird body masks (excluding surrounding branches & bokeh).
2. True native-pixel crop extraction (1:1 JPG pixels; fast embedded preview OR half-size rawpy sensor
   pixels for RAW files) avoids downscaling blur away.
3. Noise-resistant, contrast-normalized multi-patch sharpness inside the eroded interior bird mask
   (top-25% peak patches = shallow-DOF friendly, plus DoG acutance + noise-subtracted Tenengrad +
   directional motion-blur check).
4. Dual-evidence fusion with multi-brand camera AF focus points (`bird_gallery.focus_point`):
   - Checks exact AF hit against bird mask & bbox
   - Performs 'Focus-Steal Verification': when AF lands outside the bird, measures sharpness S_af at
     the AF point and compares against S_bird to catch foreground branch / background focus stealing.
"""

from __future__ import annotations

import math
import os
import sys
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import cv2
import numpy as np
from PIL import Image, ImageOps

ROOT_DIR = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from bird_gallery.focus_point import FocusBox, FocusPointInfo, extract_focus_points
from bird_gallery.image_io import is_raw_file

COCO_BIRD_CLASS_ID = 14
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff", ".bmp"}
RAW_EXTENSIONS = {".arw", ".cr2", ".cr3", ".nef", ".nrw", ".raf", ".dng", ".orf", ".rw2", ".pef", ".srw"}
SUPPORTED_EXTENSIONS = IMAGE_EXTENSIONS | RAW_EXTENSIONS

MODEL_CATALOG: dict[str, dict[str, str]] = {
    "yolo11n-seg": {
        "filename": "yolo11n-seg.onnx",
        "label": "极速版 YOLO11n-seg (11 MB)",
        "url": "https://huggingface.co/unileon-robotics/YOLO11-ONNX/resolve/main/yolo11n-seg.onnx",
    },
    "yolo11s-seg": {
        "filename": "yolo11s-seg.onnx",
        "label": "高精度 YOLO11s-seg (39 MB)",
        "url": "https://huggingface.co/unileon-robotics/YOLO11-ONNX/resolve/main/yolo11s-seg.onnx",
    },
}

DEFAULT_MODEL_DIR = ROOT_DIR / ".bird_gallery_cache" / "models" / "focus_detector"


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
    """Single detected bird with normalized bbox, coarse contour polygon, and local sharpness stats."""

    bbox_norm: tuple[float, float, float, float]  # (x1, y1, x2, y2) in [0, 1]
    detect_conf: float
    sharpness_score: float  # 0..100 final combined sharpness
    acutance_score: float   # 0..100 DoG fine/coarse edge acutance
    energy_score: float     # 0..100 noise-subtracted Tenengrad gradient energy
    noise_sigma: float      # Estimated high-freq noise std
    motion_ratio: float     # 0..1 directional isotropy (1.0 = isotropic, <0.45 = strong directional smear)
    crop_px_size: tuple[int, int]  # (w, h) in pixels where sharpness was measured
    peak_patch_norm: tuple[float, float, float, float] | None = None  # sharpest sub-region inside bird
    contour_norm: list[tuple[float, float]] = field(default_factory=list)  # simplified bird silhouette polygon
    af_on_mask: bool | None = None
    af_on_bbox: bool | None = None
    af_edge_dist: float | None = None


@dataclass(slots=True)
class FocusEvalResult:
    """Complete dual-evidence focus evaluation result for one photo."""

    file_path: str
    file_name: str
    verdict: str  # "sharp" | "marginal" | "out_of_focus" | "no_bird" | "error"
    verdict_label: str
    reason: str
    overall_score: float  # 0..100
    bird_sharpness: float  # 0..100
    af_point_sharpness: float | None  # 0..100 measured at AF point when AF is outside bird
    focus_stolen: bool
    af_status: str  # "hit_mask" | "hit_bbox" | "missed" | "stolen" | "no_af"
    af_info: FocusPointInfo | None
    exif: QuickExifInfo
    primary_bird: BirdFocusTarget | None
    all_birds: list[BirdFocusTarget] = field(default_factory=list)
    image_size: tuple[int, int] = (0, 0)
    pixel_source: str = "jpg_1to1"  # "jpg_1to1" | "raw_thumb" | "raw_half"
    elapsed_ms: float = 0.0
    error_message: str = ""
    burst_rank: int | None = None
    burst_size: int | None = None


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
        return np.ascontiguousarray(cv2.rotate(arr, cv2.ROTATE_180))
    if orientation == 6:
        return np.ascontiguousarray(cv2.rotate(arr, cv2.ROTATE_90_CLOCKWISE))
    if orientation == 8:
        return np.ascontiguousarray(cv2.rotate(arr, cv2.ROTATE_90_COUNTERCLOCKWISE))
    if orientation == 2:
        return np.ascontiguousarray(cv2.flip(arr, 1))
    if orientation == 4:
        return np.ascontiguousarray(cv2.flip(arr, 0))
    if orientation == 5:
        return np.ascontiguousarray(cv2.rotate(cv2.flip(arr, 1), cv2.ROTATE_90_COUNTERCLOCKWISE))
    if orientation == 7:
        return np.ascontiguousarray(cv2.rotate(cv2.flip(arr, 1), cv2.ROTATE_90_CLOCKWISE))
    return arr


def _decode_jpeg_bytes_fast(raw_bytes: bytes, orientation: int = 1) -> np.ndarray | None:
    buf = np.frombuffer(raw_bytes, dtype=np.uint8)
    bgr = cv2.imdecode(buf, cv2.IMREAD_COLOR)
    if bgr is None or bgr.size == 0:
        return None
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    return _apply_exif_orient_rgb(rgb, orientation)


def _load_rgb_for_eval(
    file_path: Path,
    *,
    raw_mode: str = "fast",
    orientation_hint: int = 1,
) -> tuple[np.ndarray, str]:
    """Load EXIF-oriented RGB numpy array using SIMD OpenCV decode where possible.

    raw_mode:
      - "fast": embedded JPEG preview (often full 26MP on Sony/Nikon/Canon! ~120ms)
      - "accurate": rawpy half-size real sensor demosaic (~220ms, true sensor micro-detail)
    """
    if not is_raw_file(file_path):
        try:
            raw_bytes = file_path.read_bytes()
            # OpenCV imdecode respects EXIF orientation automatically by default (IMREAD_COLOR)
            buf = np.frombuffer(raw_bytes, dtype=np.uint8)
            bgr = cv2.imdecode(buf, cv2.IMREAD_COLOR)
            if bgr is not None and bgr.size > 0:
                return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB), "jpg_1to1"
        except Exception:
            pass
        with Image.open(file_path) as im:
            im = ImageOps.exif_transpose(im).convert("RGB")
            return np.asarray(im, dtype=np.uint8), "jpg_1to1"

    import io
    import rawpy

    if raw_mode == "fast":
        try:
            with rawpy.imread(str(file_path)) as raw:
                thumb = raw.extract_thumb()
            if thumb.format == rawpy.ThumbFormat.JPEG:
                # Embedded JPEG may lack internal EXIF Orientation tag while parent RAW has it;
                # decode with IMREAD_IGNORE_ORIENTATION if parent RAW orientation != 1, else let OpenCV orient.
                if orientation_hint != 1:
                    buf = np.frombuffer(thumb.data, dtype=np.uint8)
                    bgr = cv2.imdecode(buf, cv2.IMREAD_COLOR | cv2.IMREAD_IGNORE_ORIENTATION)
                    if bgr is not None and bgr.shape[0] >= 480 and bgr.shape[1] >= 480:
                        return _apply_exif_orient_rgb(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB), orientation_hint), "raw_thumb"
                else:
                    arr = _decode_jpeg_bytes_fast(thumb.data, 1)
                    if arr is not None and arr.shape[0] >= 480 and arr.shape[1] >= 480:
                        return arr, "raw_thumb"
            elif thumb.format == rawpy.ThumbFormat.BITMAP:
                arr = np.asarray(thumb.data, dtype=np.uint8)
                if arr.ndim == 3 and arr.shape[0] >= 480:
                    return _apply_exif_orient_rgb(arr[:, :, :3], orientation_hint), "raw_thumb"
        except Exception:
            pass

    # Accurate mode (or fallback if embedded preview missing/tiny): half-size real sensor pixels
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
    x_clip = np.clip(x, -30.0, 30.0)
    return 1.0 / (1.0 + np.exp(-x_clip))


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
        iou = inter / union
        order = rest[iou <= iou_thresh]
    return keep


def ensure_model_downloaded(
    model_key: str = "yolo11s-seg",
    model_dir: Path = DEFAULT_MODEL_DIR,
    on_progress: Callable[[int, int], None] | None = None,
) -> Path:
    spec = MODEL_CATALOG.get(model_key, MODEL_CATALOG["yolo11s-seg"])
    model_dir.mkdir(parents=True, exist_ok=True)
    dest = model_dir / spec["filename"]
    if dest.is_file() and dest.stat().st_size > 2_000_000:
        return dest
    part = dest.with_suffix(".onnx.part")
    req = urllib.request.Request(spec["url"], headers={"User-Agent": "BirdGalleryStudio/1.2"})
    try:
        with urllib.request.urlopen(req, timeout=120) as resp, part.open("wb") as fh:
            total_hdr = resp.headers.get("Content-Length")
            total = int(total_hdr) if total_hdr and total_hdr.isdigit() else 0
            done = 0
            while True:
                chunk = resp.read(262_144)
                if not chunk:
                    break
                fh.write(chunk)
                done += len(chunk)
                if on_progress:
                    on_progress(done, total)
        os.replace(part, dest)
    except Exception:
        part.unlink(missing_ok=True)
        raise
    return dest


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
        """Detect birds in RGB image.

        Returns list of `(bbox_norm, confidence, mask_proto_160_cropped)` where mask is a uint8 binary mask
        at prototype resolution aligned to the unpadded image aspect ratio.
        """
        img_h, img_w = rgb.shape[:2]
        if img_h < 16 or img_w < 16:
            return []

        scale = min(self.in_w / float(img_w), self.in_h / float(img_h))
        new_w = max(1, int(round(img_w * scale)))
        new_h = max(1, int(round(img_h * scale)))
        resized = cv2.resize(rgb, (new_w, new_h), interpolation=cv2.INTER_LINEAR)

        pad_x = (self.in_w - new_w) // 2
        pad_y = (self.in_h - new_h) // 2
        canvas = np.full((self.in_h, self.in_w, 3), 114, dtype=np.uint8)
        canvas[pad_y : pad_y + new_h, pad_x : pad_x + new_w] = resized

        blob = np.ascontiguousarray(canvas.transpose(2, 0, 1)[None, :, :, :], dtype=np.float32) * (1.0 / 255.0)
        outputs = self._session.run(None, {self._input_name: blob})

        pred = outputs[0][0]  # [116, N]
        protos = outputs[1][0] if len(outputs) > 1 else None  # [32, mh, mw]

        if pred.shape[0] < 84:
            return []

        bird_scores = pred[4 + COCO_BIRD_CLASS_ID, :]
        keep_mask = bird_scores >= self.conf_thresh
        if not np.any(keep_mask):
            return []

        sel = pred[:, keep_mask]
        scores = bird_scores[keep_mask]

        cx, cy, bw, bh = sel[0], sel[1], sel[2], sel[3]
        x1 = cx - bw * 0.5
        y1 = cy - bh * 0.5
        x2 = cx + bw * 0.5
        y2 = cy + bh * 0.5
        boxes_in = np.stack([x1, y1, x2, y2], axis=1)

        keep_idx = _nms_xyxy(boxes_in, scores, iou_thresh=self.iou_thresh)
        if not keep_idx:
            return []

        results: list[tuple[tuple[float, float, float, float], float, np.ndarray]] = []
        mh, mw = (protos.shape[1], protos.shape[2]) if protos is not None else (0, 0)
        protos_flat = protos.reshape(protos.shape[0], -1) if protos is not None else None
        scale_mx = mw / float(self.in_w) if mw else 0.0
        scale_my = mh / float(self.in_h) if mh else 0.0

        # Unpadded region in prototype coordinates
        pm_x1 = max(0, int(round(pad_x * scale_mx)))
        pm_y1 = max(0, int(round(pad_y * scale_my)))
        pm_x2 = min(mw, max(pm_x1 + 1, int(round((pad_x + new_w) * scale_mx))))
        pm_y2 = min(mh, max(pm_y1 + 1, int(round((pad_y + new_h) * scale_my))))

        for ki in keep_idx[:8]:
            bx1, by1, bx2, by2 = boxes_in[ki]
            # Convert from letterbox input coordinates back to normalized [0, 1] image coordinates
            nx1 = max(0.0, min(1.0, (float(bx1) - pad_x) / float(new_w)))
            ny1 = max(0.0, min(1.0, (float(by1) - pad_y) / float(new_h)))
            nx2 = max(0.0, min(1.0, (float(bx2) - pad_x) / float(new_w)))
            ny2 = max(0.0, min(1.0, (float(by2) - pad_y) / float(new_h)))
            if (nx2 - nx1) < 0.012 or (ny2 - ny1) < 0.012:
                continue

            mask_unpadded = np.zeros((pm_y2 - pm_y1, pm_x2 - pm_x1), dtype=np.uint8)
            if protos_flat is not None and sel.shape[0] >= 84 + protos.shape[0]:
                coeffs = sel[84 : 84 + protos.shape[0], ki]
                logits = (coeffs @ protos_flat).reshape(mh, mw)
                prob = _sigmoid(logits)
                # Restrict mask strictly to detection bbox in proto space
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
    """Fast Immerkaer 3x3 high-pass noise std estimator (robust against real image edges)."""
    if gray.shape[0] < 8 or gray.shape[1] < 8:
        return 1.0
    kernel = np.array([[1.0, -2.0, 1.0], [-2.0, 4.0, -2.0], [1.0, -2.0, 1.0]], dtype=np.float32)
    resp = np.abs(cv2.filter2D(gray, cv2.CV_32F, kernel))
    if mask is not None and mask.shape == gray.shape:
        vals = resp[mask > 0]
        if vals.size < 32:
            vals = resp.reshape(-1)
    else:
        vals = resp.reshape(-1)
    # Use median (robust MAD) instead of mean so crisp feather textures don't inflate noise estimate!
    med = float(np.median(vals))
    sigma = med * 1.4826 / 6.0
    return max(0.3, min(25.0, sigma))


def _measure_region_sharpness(
    rgb_crop: np.ndarray,
    mask_crop: np.ndarray | None,
    *,
    iso: int | None = None,
    pixel_scale_hint: float = 1.0,
) -> tuple[float, float, float, float, float, tuple[float, float, float, float] | None]:
    """Measure noise-immune optical focus sharpness via Structure-Tensor Coherent Edge-Slope Ratio.

    Defeats high-ISO grain (via structure-tensor coherence) and high-contrast defocus (via contrast-invariant
    fine-vs-medium edge steepness G_fine_coh / G_med combined via geometric mean).

    Returns:
      (combined_score, slope_score, energy_score, noise_sigma, motion_isotropy, peak_patch_rel_norm)
    """
    h, w = rgb_crop.shape[:2]
    if h < 12 or w < 12:
        return 0.0, 0.0, 0.0, 0.0, 1.0, None

    # Cap only enormous close-up portraits (>1400px) so we NEVER squash away 3-4px focus blur on normal birds!
    max_work_edge = 1400
    long_e = max(h, w)
    if long_e > max_work_edge:
        sc = max_work_edge / float(long_e)
        nw, nh = max(16, int(round(w * sc))), max(16, int(round(h * sc)))
        rgb_work = cv2.resize(rgb_crop, (nw, nh), interpolation=cv2.INTER_AREA)
        mask_work = (
            cv2.resize(mask_crop, (nw, nh), interpolation=cv2.INTER_NEAREST)
            if mask_crop is not None
            else None
        )
    else:
        rgb_work = rgb_crop
        mask_work = mask_crop

    wh, ww = rgb_work.shape[:2]
    gray = cv2.cvtColor(rgb_work, cv2.COLOR_RGB2GRAY).astype(np.float32)

    # Erode bird mask slightly inward so outer sky/bokeh silhouette never fakes internal feather sharpness
    eval_mask: np.ndarray
    if mask_work is not None and np.count_nonzero(mask_work) >= max(48, int(wh * ww * 0.05)):
        erode_r = max(1, min(8, int(round(min(wh, ww) * 0.04))))
        k_erode = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (erode_r * 2 + 1, erode_r * 2 + 1))
        eroded = cv2.erode(mask_work, k_erode, iterations=1)
        eval_mask = eroded if np.count_nonzero(eroded) >= max(48, int(np.count_nonzero(mask_work) * 0.25)) else mask_work
    else:
        eval_mask = np.zeros((wh, ww), dtype=np.uint8)
        y0, y1 = int(wh * 0.12), max(int(wh * 0.88), int(wh * 0.12) + 4)
        x0, x1 = int(ww * 0.12), max(int(ww * 0.88), int(ww * 0.12) + 4)
        eval_mask[y0:y1, x0:x1] = 1

    # 1. Noise floor estimation (robust MAD Immerkaer + high-ISO suppression)
    sigma_est = _estimate_noise_sigma(gray, eval_mask)
    eff_iso = int(iso) if iso is not None else 400
    f_sig = 0.50 if eff_iso < 2000 else (0.85 if eff_iso < 6400 else 1.10)

    # 2. Fine-scale (1-2px feather barbs / eye catchlight) vs Medium-scale (4-5px coarse structure) gradients
    y_fine = cv2.GaussianBlur(gray, (0, 0), sigmaX=f_sig)
    y_med = cv2.GaussianBlur(gray, (0, 0), sigmaX=2.50)

    gxf = cv2.Sobel(y_fine, cv2.CV_32F, 1, 0, ksize=3) * 0.25
    gyf = cv2.Sobel(y_fine, cv2.CV_32F, 0, 1, ksize=3) * 0.25
    gf = np.sqrt(gxf * gxf + gyf * gyf)

    gxm = cv2.Sobel(y_med, cv2.CV_32F, 1, 0, ksize=3) * 0.25
    gym = cv2.Sobel(y_med, cv2.CV_32F, 0, 1, ksize=3) * 0.25
    gm = np.sqrt(gxm * gxm + gym * gym)

    # 3. Structure-tensor directional coherence (annihilates isotropic ISO 3200-12800 grain!)
    jxx = cv2.GaussianBlur(gxf * gxf, (0, 0), sigmaX=1.8)
    jyy = cv2.GaussianBlur(gyf * gyf, (0, 0), sigmaX=1.8)
    jxy = cv2.GaussianBlur(gxf * gyf, (0, 0), sigmaX=1.8)
    tr = jxx + jyy + 1e-5
    diff = np.sqrt(np.maximum(0.0, (jxx - jyy) ** 2 + 4.0 * jxy * jxy))
    coh = np.clip(diff / tr, 0.0, 1.0)
    gf_coh = np.maximum(0.0, gf * (coh ** 1.4) - sigma_est * 0.70)

    def _score_values(p_gm: np.ndarray, p_gfc: np.ndarray, p_gx: np.ndarray, p_gy: np.ndarray) -> tuple[float, float, float, float] | None:
        edge_thr = max(3.5 + sigma_est * 0.9, float(np.percentile(p_gm, 78)))
        edges = p_gm >= edge_thr
        if np.count_nonzero(edges) < 10:
            return None
        ratios = p_gfc[edges] / (p_gm[edges] + 1.2)
        slope_q75 = float(np.percentile(ratios, 75))
        mag_q85 = float(np.percentile(p_gfc[edges], 85))

        slope_s = min(100.0, max(0.0, (slope_q75 - 1.05) / 0.95 * 100.0))
        lo_m, hi_m = math.log1p(7.0), math.log1p(55.0)
        mag_s = min(100.0, max(0.0, (math.log1p(mag_q85) - lo_m) / (hi_m - lo_m) * 100.0))

        # Geometric mean requires BOTH steep optical edge AND genuine coherent micro-detail
        if slope_s <= 0.5 or mag_s <= 0.5:
            comb_s = 0.0
        else:
            comb_s = (slope_s ** 0.58) * (mag_s ** 0.42)

        ax = float(np.mean(np.abs(p_gx[edges]))) + 1e-4
        ay = float(np.mean(np.abs(p_gy[edges]))) + 1e-4
        isotropy = min(ax, ay) / max(ax, ay)
        if isotropy < 0.36 and slope_s < 65.0:
            comb_s *= 0.86
        return comb_s, slope_s, mag_s, isotropy

    # 4. Overlapping local patches to pick sharpest focused region (head/eye/mantle; shallow-DOF friendly!)
    grid_n = 4 if min(wh, ww) >= 120 else (3 if min(wh, ww) >= 64 else 2)
    step_y = max(16, wh // grid_n)
    step_x = max(16, ww // grid_n)

    patch_stats: list[tuple[float, float, float, float, tuple[float, float, float, float]]] = []
    for py in range(0, max(1, wh - step_y // 2), max(10, step_y // 2)):
        py2 = min(wh, py + step_y)
        if py2 - py < 12:
            continue
        for px in range(0, max(1, ww - step_x // 2), max(10, step_x // 2)):
            px2 = min(ww, px + step_x)
            if px2 - px < 12:
                continue
            pm = eval_mask[py:py2, px:px2] > 0
            cov = float(np.count_nonzero(pm)) / float(pm.size)
            if cov < 0.48:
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


def _extract_contour_norm(mask_unpadded: np.ndarray) -> list[tuple[float, float]]:
    if mask_unpadded.size == 0 or np.count_nonzero(mask_unpadded) == 0:
        return []
    mh, mw = mask_unpadded.shape[:2]
    cnts, _ = cv2.findContours(mask_unpadded, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not cnts:
        return []
    largest = max(cnts, key=cv2.contourArea)
    eps = 0.012 * cv2.arcLength(largest, True)
    approx = cv2.approxPolyDP(largest, eps, True)
    pts = [(float(pt[0][0]) / float(mw), float(pt[0][1]) / float(mh)) for pt in approx]
    return pts


def _check_af_hit(
    af_box: FocusBox,
    bbox_norm: tuple[float, float, float, float],
    mask_unpadded: np.ndarray,
) -> tuple[bool, bool, float]:
    """Check whether camera AF box hits exact bird mask, hits bbox, and distance to bird contour."""
    x1, y1, x2, y2 = bbox_norm
    fx1 = max(0.0, af_box.nx - af_box.nw * 0.5)
    fy1 = max(0.0, af_box.ny - af_box.nh * 0.5)
    fx2 = min(1.0, af_box.nx + af_box.nw * 0.5)
    fy2 = min(1.0, af_box.ny + af_box.nh * 0.5)

    # 1. BBox overlap or center inside bbox (with 1.5% tolerance for micro-crop alignment)
    tol = 0.015
    on_bbox = (fx2 >= x1 - tol) and (fx1 <= x2 + tol) and (fy2 >= y1 - tol) and (fy1 <= y2 + tol)

    # 2. Exact pixel-mask hit check (catches branches inside rectangular bbox corners!)
    on_mask = False
    dist_norm = 0.0
    if mask_unpadded.size > 0 and np.count_nonzero(mask_unpadded) > 0:
        mh, mw = mask_unpadded.shape[:2]
        mx1 = max(0, min(mw - 1, int(math.floor(fx1 * mw))))
        my1 = max(0, min(mh - 1, int(math.floor(fy1 * mh))))
        mx2 = max(mx1 + 1, min(mw, int(math.ceil(fx2 * mw))))
        my2 = max(my1 + 1, min(mh, int(math.ceil(fy2 * mh))))
        # Expand tiny 1px AF box slightly to 3x3 in proto space (~1.5% frame) for fair hit radius
        mx1 = max(0, mx1 - 1)
        my1 = max(0, my1 - 1)
        mx2 = min(mw, mx2 + 1)
        my2 = min(mh, my2 + 1)
        on_mask = bool(np.any(mask_unpadded[my1:my2, mx1:mx2] > 0))
        if not on_mask:
            ys, xs = np.nonzero(mask_unpadded)
            cx_m = af_box.nx * mw
            cy_m = af_box.ny * mh
            dx = (xs - cx_m) / float(mw)
            dy = (ys - cy_m) / float(mh)
            dist_norm = float(np.sqrt(np.min(dx * dx + dy * dy)))
    else:
        on_mask = on_bbox
        if not on_bbox:
            dx = max(0.0, x1 - af_box.nx, af_box.nx - x2)
            dy = max(0.0, y1 - af_box.ny, af_box.ny - y2)
            dist_norm = math.hypot(dx, dy)

    return on_mask, on_bbox, round(dist_norm, 4)


class FocusDetectionEngine:
    """High-level coordinator combining YOLO11-seg bird masking + 1:1 sharpness + camera AF dual-evidence."""

    def __init__(
        self,
        model_key: str = "yolo11s-seg",
        *,
        model_dir: Path = DEFAULT_MODEL_DIR,
        sharp_threshold: float = 60.0,
        blur_threshold: float = 45.0,
        raw_mode: str = "fast",
    ) -> None:
        self.model_key = model_key
        self.model_dir = model_dir
        self.sharp_threshold = float(sharp_threshold)
        self.blur_threshold = float(blur_threshold)
        self.raw_mode = raw_mode
        self._detector: YoloSegBirdDetector | None = None
        self._loaded_model_key: str = ""

    def set_model(self, model_key: str) -> None:
        if model_key != self.model_key:
            self.model_key = model_key
            self._detector = None
            self._loaded_model_key = ""

    def ensure_detector(self, on_progress: Callable[[int, int], None] | None = None) -> YoloSegBirdDetector:
        if self._detector is not None and self._loaded_model_key == self.model_key:
            return self._detector
        model_path = ensure_model_downloaded(self.model_key, self.model_dir, on_progress=on_progress)
        self._detector = YoloSegBirdDetector(model_path, conf_thresh=0.22)
        self._loaded_model_key = self.model_key
        return self._detector

    def evaluate_photo(
        self,
        file_path: str | Path,
        *,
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
                verdict="error",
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

        # Stage 1B: AF-Guided 2.2x Zoomed Crop Fallback for small/distant/occluded birds!
        if not raw_dets and primary_af is not None and img_w >= 800 and img_h >= 600:
            win_frac = 0.45
            rw = max(320, int(round(img_w * win_frac)))
            rh = max(240, int(round(img_h * win_frac)))
            zx1 = max(0, min(img_w - rw, int(round(primary_af.nx * img_w - rw * 0.5))))
            zy1 = max(0, min(img_h - rh, int(round(primary_af.ny * img_h - rh * 0.5))))
            zoom_rgb = rgb[zy1 : zy1 + rh, zx1 : zx1 + rw]
            zoom_dets = detector.detect(zoom_rgb)
            if zoom_dets:
                # Remap zoom crop detections & masks cleanly back to full-frame normalized coordinates
                mapped: list[tuple[tuple[float, float, float, float], float, np.ndarray]] = []
                for (bx1, by1, bx2, by2), conf, zmask in zoom_dets:
                    fnx1 = (zx1 + bx1 * rw) / float(img_w)
                    fny1 = (zy1 + by1 * rh) / float(img_h)
                    fnx2 = (zx1 + bx2 * rw) / float(img_w)
                    fny2 = (zy1 + by2 * rh) / float(img_h)
                    # Place zoomed mask onto a high-res full-frame mask canvas so tail/branch edges stay tight
                    full_mw = 360
                    full_mh = max(120, int(round(full_mw * img_h / float(img_w))))
                    full_mask = np.zeros((full_mh, full_mw), dtype=np.uint8)
                    if zmask.size > 0 and np.count_nonzero(zmask) > 0:
                        px1 = max(0, min(full_mw - 1, int(round(zx1 / float(img_w) * full_mw))))
                        py1 = max(0, min(full_mh - 1, int(round(zy1 / float(img_h) * full_mh))))
                        px2 = max(px1 + 1, min(full_mw, int(round((zx1 + rw) / float(img_w) * full_mw))))
                        py2 = max(py1 + 1, min(full_mh, int(round((zy1 + rh) / float(img_h) * full_mh))))
                        resized_zm = cv2.resize(zmask, (px2 - px1, py2 - py1), interpolation=cv2.INTER_NEAREST)
                        full_mask[py1:py2, px1:px2] = resized_zm
                    mapped.append(((fnx1, fny1, fnx2, fny2), conf, full_mask))
                raw_dets = mapped

        if not raw_dets:
            return FocusEvalResult(
                file_path=str(p),
                file_name=p.name,
                verdict="no_bird",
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
        bird_masks: list[np.ndarray] = []

        for bbox_norm, conf, mask_unpadded in raw_dets:
            nx1, ny1, nx2, ny2 = bbox_norm
            x1 = max(0, min(img_w - 1, int(math.floor(nx1 * img_w))))
            y1 = max(0, min(img_h - 1, int(math.floor(ny1 * img_h))))
            x2 = max(x1 + 1, min(img_w, int(math.ceil(nx2 * img_w))))
            y2 = max(y1 + 1, min(img_h, int(math.ceil(ny2 * img_h))))

            crop_rgb = rgb[y1:y2, x1:x2]
            ch, cw = crop_rgb.shape[:2]

            # Resize bird mask strictly to the crop
            mask_crop: np.ndarray | None = None
            if mask_unpadded.size > 0 and np.count_nonzero(mask_unpadded) > 0:
                mh, mw = mask_unpadded.shape[:2]
                mx1 = max(0, min(mw - 1, int(math.floor(nx1 * mw))))
                my1 = max(0, min(mh - 1, int(math.floor(ny1 * mh))))
                mx2 = max(mx1 + 1, min(mw, int(math.ceil(nx2 * mw))))
                my2 = max(my1 + 1, min(mh, int(math.ceil(ny2 * mh))))
                sub_m = mask_unpadded[my1:my2, mx1:mx2]
                if sub_m.size > 0 and np.count_nonzero(sub_m) > 0:
                    mask_crop = cv2.resize(sub_m, (cw, ch), interpolation=cv2.INTER_NEAREST)

            comb, acut, ener, sig_n, mot_r, rel_peak = _measure_region_sharpness(
                crop_rgb,
                mask_crop,
                iso=exif.iso,
                pixel_scale_hint=scale_hint,
            )

            peak_norm: tuple[float, float, float, float] | None = None
            if rel_peak is not None:
                rx1, ry1, rx2, ry2 = rel_peak
                bw_n, bh_n = (nx2 - nx1), (ny2 - ny1)
                peak_norm = (nx1 + rx1 * bw_n, ny1 + ry1 * bh_n, nx1 + rx2 * bw_n, ny1 + ry2 * bh_n)

            af_on_mask: bool | None = None
            af_on_bbox: bool | None = None
            af_dist: float | None = None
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
            bird_masks.append(mask_unpadded)

        # Pick primary target: prioritize bird hit by AF point, then sharpest/largest prominent bird
        def _target_rank(t: BirdFocusTarget) -> tuple[int, float]:
            hit_pri = 2 if t.af_on_mask else (1 if t.af_on_bbox else 0)
            area = (t.bbox_norm[2] - t.bbox_norm[0]) * (t.bbox_norm[3] - t.bbox_norm[1])
            return (hit_pri, t.detect_conf * (0.4 + min(1.0, math.sqrt(area) * 2.5)) + t.sharpness_score * 0.005)

        primary_idx = max(range(len(birds)), key=lambda i: _target_rank(birds[i]))
        primary = birds[primary_idx]

        # Focus-Steal Verification: when AF point missed the bird's actual body mask, measure sharpness at the AF point!
        af_point_sharp: float | None = None
        focus_stolen = False
        if primary_af is None:
            af_status = "no_af"
        elif primary.af_on_mask:
            af_status = "hit_mask"
        else:
            # Measure sharpness right around the camera AF box (e.g. foreground leaf or branch!)
            half_w = max(0.035, primary_af.nw * 0.8)
            half_h = max(0.035, primary_af.nh * 0.8)
            ax1 = max(0, min(img_w - 16, int(round((primary_af.nx - half_w) * img_w))))
            ay1 = max(0, min(img_h - 16, int(round((primary_af.ny - half_h) * img_h))))
            ax2 = max(ax1 + 16, min(img_w, int(round((primary_af.nx + half_w) * img_w))))
            ay2 = max(ay1 + 16, min(img_h, int(round((primary_af.ny + half_h) * img_h))))
            af_crop = rgb[ay1:ay2, ax1:ax2]
            af_s, _, _, _, _, _ = _measure_region_sharpness(af_crop, None, iso=exif.iso, pixel_scale_hint=scale_hint)
            af_point_sharp = af_s
            if af_s >= max(44.0, b_thr + 8.0) and (af_s - primary.sharpness_score) >= 11.0:
                focus_stolen = True
                af_status = "stolen"
            elif primary.af_on_bbox:
                af_status = "hit_bbox"
            else:
                af_status = "missed"

        # ---- Dual-Evidence Verdict Fusion ----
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
            overall_score=round(overall, 1),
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
    """Pure dual-evidence decision function (instant O(1) live re-classification when user adjusts sliders)."""
    s_thr = float(sharp_threshold)
    b_thr = min(s_thr - 4.0, float(blur_threshold))

    if s_bird >= s_thr:
        verdict = "sharp"
        if af_status == "hit_mask":
            verdict_label = "确认合焦"
            reason = f"双依据一致：鸟体清晰 ({s_bird:.1f}) 且对焦点精准落在鸟体轮廓内"
        elif af_status == "hit_bbox":
            verdict_label = "合焦"
            reason = f"鸟体清晰 ({s_bird:.1f})，对焦点落在鸟体边缘区域"
        elif af_status == "no_af":
            verdict_label = "合焦"
            reason = f"鸟体像素清晰 ({s_bird:.1f})（无相机对焦点 EXIF，以鸟体 1:1 锐度判定）"
        else:
            verdict_label = "合焦（重构图）"
            reason = f"鸟体实际清晰 ({s_bird:.1f})，对焦点位于鸟体外（疑似先对焦后平移构图）"
        overall = min(100.0, s_bird + (4.0 if af_status == "hit_mask" else 0.0))
    elif s_bird >= b_thr:
        if focus_stolen and af_point_sharp is not None:
            verdict = "out_of_focus"
            verdict_label = "跑焦（被抢焦）"
            reason = (
                f"对焦点落在鸟体外，且焦点处锐度 ({af_point_sharp:.1f}) 明显高于鸟体 ({s_bird:.1f})，"
                f"实锤前景树枝或背景抢焦"
            )
            overall = max(0.0, s_bird - 12.0)
        else:
            verdict = "marginal"
            verdict_label = "临界 / 略柔"
            if af_status == "hit_mask":
                if motion_ratio < 0.42:
                    reason = f"对焦点命中鸟体但锐度偏柔 ({s_bird:.1f})，检测到方向模糊（疑似快门偏慢/抖动）"
                else:
                    reason = f"对焦点命中鸟体，但细节处于临界区 ({s_bird:.1f})，建议 1:1 放大确认"
            elif af_status == "no_af":
                reason = f"鸟体锐度处于临界区 ({s_bird:.1f})，无对焦点元数据，建议放大确认"
            else:
                reason = f"鸟体锐度偏柔 ({s_bird:.1f}) 且对焦点偏离鸟体轮廓（偏移 {af_edge_dist or 0:.1%}），建议复核"
            overall = s_bird
    else:
        verdict = "out_of_focus"
        if focus_stolen and af_point_sharp is not None:
            verdict_label = "跑焦（被抢焦）"
            reason = (
                f"鸟体模糊 ({s_bird:.1f}) 且对焦点落于鸟体外、焦点处锐度高达 {af_point_sharp:.1f}（树枝/背景抢焦）"
            )
        elif af_status == "hit_mask":
            verdict_label = "脱焦 / 抖动糊"
            if motion_ratio < 0.42:
                reason = f"对焦点在鸟体上但鸟体明显糊 ({s_bird:.1f})，疑似快门过慢或追焦抖动"
            else:
                reason = f"对焦点虽命中鸟体，但鸟体实拍模糊 ({s_bird:.1f})（追焦滞后或微失焦）"
        else:
            verdict_label = "脱焦 / 跑焦"
            reason = f"鸟体明显模糊 ({s_bird:.1f})" + (
                " 且对焦点脱靶" if af_status in ("missed", "hit_bbox") else ""
            )
        overall = max(0.0, s_bird - (8.0 if focus_stolen else 0.0))

    return verdict, verdict_label, reason, round(overall, 1)


def reclassify_result(res: FocusEvalResult, *, sharp_threshold: float, blur_threshold: float) -> None:
    """Re-apply verdict thresholds in-place without re-running neural inference."""
    if res.primary_bird is None or res.verdict in ("no_bird", "error"):
        return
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
