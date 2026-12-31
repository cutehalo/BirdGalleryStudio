"""Bird-Safe Stealth Share & Anti-Compression Image Processing Engine (100% pure Pillow + numpy, zero cv2).

Features:
- Manual non-destructive normalized crop `(x, y, w, h)` + smart bird-centered framing helper.
- Platform anti-compression presets (Xiaohongshu, WeChat Moments, Weibo, BirdReport).
- Real-time pure-numpy feather micro-sharpening (USM), brightness, contrast & saturation tuning.
- Strict Privacy Shield: constructs a brand-new sanitized EXIF block stripping GPSInfo (0x8825),
  MakerNote (0x927C), Body/Lens Serial Numbers, and local paths while optionally keeping safe optical EXIF.
- Automatic ICC-to-sRGB conversion so Display-P3 / AdobeRGB bird photos never turn dull on mobile apps.
- Optional subtle translucent corner signature anti-theft mark.
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps

try:
    from PIL import ImageCms
except Exception:  # pragma: no cover
    ImageCms = None  # type: ignore[assignment]


@dataclass(frozen=True, slots=True)
class SharePlatformPreset:
    key: str
    label: str
    subtitle: str
    default_ratio: str  # "3:4" | "4:5" | "1:1" | "4:3" | "16:9" | "original" | "free"
    max_long_edge: int
    jpeg_quality: int
    max_file_mb: float
    sharpen_amount: int


SHARE_PRESETS: dict[str, SharePlatformPreset] = {
    "xiaohongshu": SharePlatformPreset(
        key="xiaohongshu",
        label="小红书高清",
        subtitle="推荐 3:4 竖图 · 1920px 防二压 + 羽质微锐",
        default_ratio="3:4",
        max_long_edge=1920,
        jpeg_quality=92,
        max_file_mb=8.0,
        sharpen_amount=28,
    ),
    "wechat_moments": SharePlatformPreset(
        key="wechat_moments",
        label="微信朋友圈",
        subtitle="1920px 控体积 <4.5MB · 避开强压糊图",
        default_ratio="free",
        max_long_edge=1920,
        jpeg_quality=90,
        max_file_mb=4.5,
        sharpen_amount=32,
    ),
    "weibo": SharePlatformPreset(
        key="weibo",
        label="微博 / 鸟网",
        subtitle="2560px 高像素原图 · 控体积 <5MB",
        default_ratio="original",
        max_long_edge=2560,
        jpeg_quality=92,
        max_file_mb=5.0,
        sharpen_amount=18,
    ),
    "birdreport": SharePlatformPreset(
        key="birdreport",
        label="记录中心辨识",
        subtitle="1600px 轻量快传 · <1.8MB 辨识清晰",
        default_ratio="original",
        max_long_edge=1600,
        jpeg_quality=88,
        max_file_mb=1.8,
        sharpen_amount=24,
    ),
}

CROP_RATIOS: tuple[tuple[str, str, float | None], ...] = (
    ("3:4", "3:4", 3.0 / 4.0),
    ("4:5", "4:5", 4.0 / 5.0),
    ("1:1", "1:1", 1.0),
    ("4:3", "4:3", 4.0 / 3.0),
    ("16:9", "16:9", 16.0 / 9.0),
    ("original", "原比例", -1.0),
    ("free", "自由", None),
)

# Strictly whitelisted safe optical EXIF tag IDs (ZERO GPS 0x8825, ZERO MakerNote 0x927C, ZERO Serials!)
_SAFE_OPTICAL_EXIF_TAGS: tuple[int, ...] = (
    271,    # Make
    272,    # Model
    33434,  # ExposureTime
    33437,  # FNumber
    34855,  # ISOSpeedRatings
    37386,  # FocalLength
    41989,  # FocalLengthIn35mmFilm
    42036,  # LensModel
)

_FORBIDDEN_PRIVACY_TAGS: frozenset[int] = frozenset({
    34853,  # GPSInfo IFD (0x8825)
    37500,  # MakerNote (0x927C)
    42033,  # BodySerialNumber (0xA431)
    42037,  # LensSerialNumber (0xA435)
    315,    # Artist
    33432,  # Copyright
    40093,  # XPAuthor
    270,    # ImageDescription
})


@dataclass(slots=True)
class StealthShareOptions:
    """Complete per-photo & global export parameters for Bird-Safe Stealth Share."""

    preset_key: str = "xiaohongshu"
    crop_norm: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0)
    max_long_edge: int = 1920
    jpeg_quality: int = 92
    max_file_mb: float = 8.0
    sharpen_amount: int = 28     # 0..100
    brightness: int = 0          # -30..+30
    contrast: int = 0            # -25..+25
    saturation: int = 0          # -25..+25
    strip_gps: bool = True
    strip_serial: bool = True
    keep_safe_exif: bool = True
    convert_srgb: bool = True
    signature_text: str = ""
    signature_opacity: int = 36  # 15..75
    signature_corner: str = "bottom_right"  # bottom_right | bottom_left | top_right | top_left


def clamp_crop_norm(crop: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    x, y, w, h = crop
    w = max(0.05, min(1.0, float(w)))
    h = max(0.05, min(1.0, float(h)))
    x = max(0.0, min(1.0 - w, float(x)))
    y = max(0.0, min(1.0 - h, float(y)))
    return (x, y, w, h)


def fit_crop_to_aspect(
    img_w: int,
    img_h: int,
    aspect_w_over_h: float | None,
    *,
    center_norm: tuple[float, float] = (0.5, 0.5),
    scale_fill: float = 1.0,
) -> tuple[float, float, float, float]:
    """Compute a centered normalized crop `(x, y, w, h)` matching *aspect_w_over_h* inside `(img_w, img_h)`."""
    if img_w <= 0 or img_h <= 0 or aspect_w_over_h is None or aspect_w_over_h <= 0:
        return (0.0, 0.0, 1.0, 1.0)
    img_ar = float(img_w) / float(img_h)
    if img_ar >= aspect_w_over_h:
        h = min(1.0, max(0.12, scale_fill))
        w = h * (aspect_w_over_h / img_ar)
    else:
        w = min(1.0, max(0.12, scale_fill))
        h = w * (img_ar / aspect_w_over_h)
    cx, cy = center_norm
    x = max(0.0, min(1.0 - w, cx - w * 0.5))
    y = max(0.0, min(1.0 - h, cy - h * 0.5))
    return clamp_crop_norm((x, y, w, h))


def compute_smart_bird_crop_norm(
    img_w: int,
    img_h: int,
    bird_bbox_norm: tuple[float, float, float, float],
    target_aspect: float | None = None,
) -> tuple[float, float, float, float]:
    """Center a balanced crop around a detected bird bbox `(x1, y1, x2, y2)` with breathing room."""
    x1, y1, x2, y2 = bird_bbox_norm
    bw = max(0.04, x2 - x1)
    bh = max(0.04, y2 - y1)
    cx = (x1 + x2) * 0.5
    cy = (y1 + y2) * 0.5 - bh * 0.04  # Slight upward bias for headroom
    ar = target_aspect if (target_aspect is not None and target_aspect > 0) else (float(img_w) / max(1.0, float(img_h)))
    img_ar = float(img_w) / max(1.0, float(img_h))

    # Give ~2.0x breathing space around the bird subject
    need_w = min(1.0, max(0.28, bw * 2.05))
    need_h = min(1.0, max(0.28, bh * 2.05))
    if (need_w * img_ar) / max(1e-5, need_h) < ar:
        need_w = need_h * (ar / img_ar)
    else:
        need_h = need_w * (img_ar / ar)
    # Re-enforce exact aspect ratio within [0, 1] bounds
    if need_w > 1.0:
        need_w = 1.0
        need_h = min(1.0, need_w * (img_ar / ar))
    if need_h > 1.0:
        need_h = 1.0
        need_w = min(1.0, need_h * (ar / img_ar))

    x = max(0.0, min(1.0 - need_w, cx - need_w * 0.5))
    y = max(0.0, min(1.0 - need_h, cy - need_h * 0.5))
    return clamp_crop_norm((x, y, need_w, need_h))


def _separable_blur_rgb(arr: np.ndarray, radius: float = 1.0) -> np.ndarray:
    """Fast pure-numpy separable 1D Gaussian blur (zero cv2)."""
    sigma = max(0.35, float(radius))
    half = max(1, int(round(sigma * 2.0)))
    xs = np.arange(-half, half + 1, dtype=np.float32)
    kernel = np.exp(-0.5 * (xs / sigma) ** 2)
    kernel /= kernel.sum()

    # Horizontal pass
    pad_h = np.pad(arr, ((0, 0), (half, half), (0, 0)), mode="edge")
    out_h = np.zeros_like(arr)
    for k, w in enumerate(kernel):
        out_h += w * pad_h[:, k : k + arr.shape[1], :]

    # Vertical pass
    pad_v = np.pad(out_h, ((half, half), (0, 0), (0, 0)), mode="edge")
    out_v = np.zeros_like(arr)
    for k, w in enumerate(kernel):
        out_v += w * pad_v[k : k + arr.shape[0], :, :]
    return out_v


def convert_image_to_srgb(pil_img: Image.Image) -> Image.Image:
    """Convert embedded Display-P3 / AdobeRGB ICC profile to standard sRGB cleanly."""
    icc_bytes = pil_img.info.get("icc_profile")
    rgb = pil_img.convert("RGB")
    if not icc_bytes or ImageCms is None:
        return rgb
    try:
        src_prof = ImageCms.ImageCmsProfile(io.BytesIO(icc_bytes))
        dst_prof = ImageCms.createProfile("sRGB")
        converted = ImageCms.profileToProfile(rgb, src_prof, dst_prof, outputMode="RGB")
        return converted if converted is not None else rgb
    except Exception:
        return rgb


def _load_signature_font(px: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for cand in (
        r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\simhei.ttf",
        r"C:\Windows\Fonts\arial.ttf",
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
    ):
        if Path(cand).exists():
            try:
                return ImageFont.truetype(cand, max(12, int(px)))
            except Exception:
                continue
    return ImageFont.load_default()


def _draw_subtle_signature(img: Image.Image, text: str, opacity_pct: int, corner: str) -> Image.Image:
    clean = (text or "").strip()
    if not clean:
        return img
    rgba = img.convert("RGBA")
    overlay = Image.new("RGBA", rgba.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    short_side = min(rgba.width, rgba.height)
    font_px = max(13, min(42, int(round(short_side * 0.023))))
    font = _load_signature_font(font_px)
    bbox = draw.textbbox((0, 0), clean, font=font)
    tw = max(1, bbox[2] - bbox[0])
    th = max(1, bbox[3] - bbox[1])
    pad = max(12, int(round(short_side * 0.026)))

    if corner == "bottom_left":
        tx, ty = pad, rgba.height - th - pad
    elif corner == "top_left":
        tx, ty = pad, pad
    elif corner == "top_right":
        tx, ty = rgba.width - tw - pad, pad
    else:
        tx, ty = rgba.width - tw - pad, rgba.height - th - pad

    alpha = int(round(max(10, min(85, opacity_pct)) * 2.55))
    sh_alpha = int(round(alpha * 0.55))
    draw.text((tx + 1, ty + 1), clean, font=font, fill=(0, 0, 0, sh_alpha))
    draw.text((tx, ty), clean, font=font, fill=(255, 255, 255, alpha))
    return Image.alpha_composite(rgba, overlay).convert("RGB")


def process_stealth_image(
    source_rgb: Image.Image,
    options: StealthShareOptions,
    *,
    preview_max_edge: int | None = None,
) -> Image.Image:
    """Apply manual crop, resize, pure-numpy tone & feather USM sharpening, and optional corner signature."""
    w, h = source_rgb.size
    cx, cy, cw, ch = clamp_crop_norm(options.crop_norm)
    x1 = int(round(cx * w))
    y1 = int(round(cy * h))
    x2 = max(x1 + 2, min(w, int(round((cx + cw) * w))))
    y2 = max(y1 + 2, min(h, int(round((cy + ch) * h))))
    cropped = source_rgb.crop((x1, y1, x2, y2))

    # Resize to target long edge (or preview cap for instant <15ms slider feedback)
    cap = preview_max_edge if preview_max_edge is not None else options.max_long_edge
    if cap and cap > 0:
        cur_long = max(cropped.width, cropped.height)
        if cur_long > cap:
            scale = cap / float(cur_long)
            nw = max(2, int(round(cropped.width * scale)))
            nh = max(2, int(round(cropped.height * scale)))
            cropped = cropped.resize((nw, nh), Image.Resampling.LANCZOS)

    need_arr = (
        options.sharpen_amount > 0
        or options.brightness != 0
        or options.contrast != 0
        or options.saturation != 0
    )
    out_img = cropped
    if need_arr:
        arr = np.asarray(cropped, dtype=np.float32)

        # 1. Brightness / gentle shadow lift (-30..+30)
        if options.brightness != 0:
            b = options.brightness / 30.0
            if b > 0:
                # Shadow-preserving gentle lift so white feathers never blow out
                norm = arr / 255.0
                gamma = 1.0 / (1.0 + 0.42 * b)
                arr = np.power(np.clip(norm, 0.0, 1.0), gamma) * 255.0
            else:
                arr = arr * (1.0 + 0.30 * b)

        # 2. Contrast (-25..+25)
        if options.contrast != 0:
            c_factor = 1.0 + (options.contrast / 25.0) * 0.32
            arr = (arr - 127.5) * c_factor + 127.5

        # 3. Natural saturation (-25..+25)
        if options.saturation != 0:
            s_factor = 1.0 + (options.saturation / 25.0) * 0.38
            luma = (
                0.2126 * arr[:, :, 0:1]
                + 0.7152 * arr[:, :, 1:2]
                + 0.0722 * arr[:, :, 2:3]
            )
            arr = luma + (arr - luma) * s_factor

        # 4. Feather anti-compression Unsharp Mask (pure numpy, radius ~0.95px)
        if options.sharpen_amount > 0:
            strength = (options.sharpen_amount / 100.0) * 1.15
            blurred = _separable_blur_rgb(arr, radius=0.95)
            detail = arr - blurred
            # Subtle noise gate so smooth bokeh stays velvety while feather barbs pop
            mask = np.abs(detail) > 2.0
            arr = arr + np.where(mask, detail * strength, detail * (strength * 0.25))

        out_img = Image.fromarray(np.clip(arr, 0.0, 255.0).astype(np.uint8), mode="RGB")

    if options.signature_text.strip():
        out_img = _draw_subtle_signature(
            out_img,
            options.signature_text,
            options.signature_opacity,
            options.signature_corner,
        )

    return out_img


def build_sanitized_exif_bytes(
    source_path: str | Path | None,
    options: StealthShareOptions,
) -> bytes | None:
    """Construct a brand-new sanitized EXIF payload with proper Exif Sub-IFD (0x8769) structure."""
    if source_path is None:
        return None
    if not options.keep_safe_exif and options.strip_gps and options.strip_serial:
        return None
    p = Path(source_path)
    if not p.exists():
        return None
    try:
        with Image.open(p) as im:
            src_exif = im.getexif()
            if not src_exif:
                return None
            clean = Image.Exif()
            try:
                src_sub = src_exif.get_ifd(0x8769)
            except Exception:
                src_sub = {}

            if options.keep_safe_exif:
                # Top-level IFD0 safe tags (Make, Model)
                for tag_id in (271, 272):
                    val = src_exif.get(tag_id)
                    if val is not None:
                        clean[tag_id] = val
                # Exif Sub-IFD (0x8769) safe optical tags (ExposureTime, FNumber, ISO, FocalLength, LensModel)
                clean_sub = clean.get_ifd(0x8769)
                for tag_id in _SAFE_OPTICAL_EXIF_TAGS:
                    if tag_id in (271, 272) or tag_id in _FORBIDDEN_PRIVACY_TAGS:
                        continue
                    val = src_sub.get(tag_id) if src_sub else None
                    if val is None:
                        val = src_exif.get(tag_id)
                    if val is not None:
                        clean_sub[tag_id] = val

            # Optional serial retention ONLY when user explicitly unchecked strip_serial
            if not options.strip_serial:
                clean_sub = clean.get_ifd(0x8769)
                for serial_tag in (42033, 42037):
                    val = (src_sub.get(serial_tag) if src_sub else None) or src_exif.get(serial_tag)
                    if val is not None:
                        clean_sub[serial_tag] = val

            # Optional GPS retention ONLY when user explicitly unchecked strip_gps
            if not options.strip_gps:
                try:
                    src_gps = src_exif.get_ifd(0x8825)
                except Exception:
                    src_gps = {}
                if src_gps:
                    clean_gps = clean.get_ifd(0x8825)
                    for k, v in src_gps.items():
                        clean_gps[k] = v

            # Enforce privacy shield explicitly
            if options.strip_gps and 34853 in clean:
                del clean[34853]
            if options.strip_serial:
                for bad in (37500, 42033, 42037):
                    if bad in clean:
                        del clean[bad]
                    if 0x8769 in clean and isinstance(clean.get_ifd(0x8769), dict):
                        clean.get_ifd(0x8769).pop(bad, None)
            for bad in (315, 33432, 40093, 270):
                if bad in clean:
                    del clean[bad]

            has_any = len(clean) > 0 or bool(clean.get_ifd(0x8769)) or (not options.strip_gps and bool(clean.get_ifd(0x8825)))
            return clean.tobytes() if has_any else None
    except Exception:
        return None


def encode_stealth_jpeg_bytes(
    processed_rgb: Image.Image,
    options: StealthShareOptions,
    *,
    source_path: str | Path | None = None,
) -> tuple[bytes, int]:
    """Encode *processed_rgb* as clean sRGB JPEG respecting max_file_mb target. Returns (jpeg_bytes, used_quality)."""
    img = processed_rgb.convert("RGB")
    exif_bytes = build_sanitized_exif_bytes(source_path, options)
    max_bytes = int(round(max(0.25, float(options.max_file_mb)) * 1024 * 1024))

    srgb_icc: bytes | None = None
    if options.convert_srgb and ImageCms is not None:
        try:
            srgb_icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
        except Exception:
            srgb_icc = None

    q = max(72, min(98, int(options.jpeg_quality)))
    best_bytes = b""
    used_q = q
    while q >= 70:
        buf = io.BytesIO()
        save_kwargs: dict[str, object] = {
            "format": "JPEG",
            "quality": q,
            "optimize": True,
            "subsampling": 0 if q >= 90 else 1,
        }
        if exif_bytes:
            save_kwargs["exif"] = exif_bytes
        if srgb_icc:
            save_kwargs["icc_profile"] = srgb_icc
        img.save(buf, **save_kwargs)
        data = buf.getvalue()
        best_bytes = data
        used_q = q
        if len(data) <= max_bytes or q <= 72:
            break
        q = max(70, q - 4)
    return best_bytes, used_q


def load_source_pil_for_share(file_path: str | Path) -> Image.Image:
    """Load full-resolution sRGB PIL image (supports both standard images and camera RAW via image_io)."""
    p = Path(file_path)
    from bird_gallery.image_io import is_raw_file, load_preview_image

    if is_raw_file(p):
        return load_preview_image(p, max_edge=None, full_raw=True)
    with Image.open(p) as im:
        oriented = ImageOps.exif_transpose(im)
        return convert_image_to_srgb(oriented)


def export_stealth_share_photo(
    source_path: str | Path,
    dest_path: str | Path,
    options: StealthShareOptions,
) -> tuple[Path, tuple[int, int], int, int]:
    """Full end-to-end Bird-Safe Stealth Share export. Returns (dest_path, (w, h), byte_size, used_quality)."""
    src_rgb = load_source_pil_for_share(source_path)
    processed = process_stealth_image(src_rgb, options)
    jpeg_bytes, used_q = encode_stealth_jpeg_bytes(processed, options, source_path=source_path)
    out_p = Path(dest_path)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_bytes(jpeg_bytes)
    return out_p, processed.size, len(jpeg_bytes), used_q
