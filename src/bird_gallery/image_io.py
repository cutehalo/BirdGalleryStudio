"""Image and camera RAW loading, EXIF + GPS extraction, and thumbnail/preview caching."""

from __future__ import annotations

import hashlib
import io
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Iterator

from PIL import Image, ImageOps, UnidentifiedImageError

from bird_gallery.config import (
    ALL_SUPPORTED_EXTENSIONS,
    SUPPORTED_IMAGE_EXTENSIONS,
    SUPPORTED_RAW_EXTENSIONS,
)
from bird_gallery.models import ExifMetadata


def is_raw_file(path: Path) -> bool:
    return path.suffix.lower() in SUPPORTED_RAW_EXTENSIONS


def is_supported_file(path: Path, include_raw: bool = True) -> bool:
    ext = path.suffix.lower()
    if include_raw:
        return ext in ALL_SUPPORTED_EXTENSIONS
    return ext in SUPPORTED_IMAGE_EXTENSIONS


def discover_photos(
    root: str | Path,
    *,
    recursive: bool = True,
    include_raw: bool = True,
) -> list[Path]:
    """Discover all supported image/RAW files under a directory or single file using fast os.scandir."""
    import os

    root_path = Path(root).expanduser().resolve()
    if not root_path.exists():
        raise FileNotFoundError(f"Path does not exist: {root_path}")
    if root_path.is_file():
        return [root_path] if is_supported_file(root_path, include_raw=include_raw) else []

    allowed = ALL_SUPPORTED_EXTENSIONS if include_raw else frozenset(SUPPORTED_IMAGE_EXTENSIONS)
    files: list[Path] = []

    def _scan_dir(dir_str: str) -> None:
        try:
            with os.scandir(dir_str) as it:
                for entry in it:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            if recursive and not entry.name.startswith("."):
                                _scan_dir(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            ext = os.path.splitext(entry.name)[1].lower()
                            if ext in allowed:
                                files.append(Path(entry.path))
                    except OSError:
                        continue
        except OSError:
            return

    _scan_dir(str(root_path))
    files.sort()
    return files


def compute_sha1(path: Path, chunk_size: int = 1 << 20) -> str:
    hasher = hashlib.sha1()
    with path.open("rb") as fh:
        while chunk := fh.read(chunk_size):
            hasher.update(chunk)
    return hasher.hexdigest()


def load_image_for_inference(path: Path) -> Image.Image:
    """Load a standard image or camera RAW file as an EXIF-oriented RGB PIL Image.

    For camera RAW files (CR3/NEF/ARW/RAF/DNG...), extracts the embedded JPEG/bitmap
    preview via rawpy first for 10x+ faster throughput, falling back to half-size
    demosaicing only when no embedded thumbnail exists.
    """
    if is_raw_file(path):
        return _load_raw_preview(path)

    with Image.open(path) as img:
        oriented = ImageOps.exif_transpose(img)
        return oriented.convert("RGB")


def load_preview_image(
    path: Path,
    max_edge: int | None = None,
    *,
    full_raw: bool = False,
) -> Image.Image:
    """Load an EXIF-oriented RGB image for Lightroom-style single-photo Loupe preview.

    - `max_edge=None` loads 100% original full resolution.
    - `full_raw=True` performs full-resolution RAW demosaicing via rawpy instead of extracting
      the embedded JPEG preview.
    """
    if full_raw and is_raw_file(path):
        img = _load_raw_full(path)
    else:
        img = load_image_for_inference(path)
    if max_edge is not None and max(img.size) > max_edge:
        copy_img = img.copy()
        copy_img.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)
        return copy_img
    return img


def _load_raw_full(path: Path) -> Image.Image:
    """Full-resolution RAW demosaic via rawpy for 1:1 Loupe inspection."""
    try:
        import rawpy
    except ImportError as exc:
        raise RuntimeError(
            "Loading camera RAW files requires `rawpy`. Install it with `uv sync`."
        ) from exc

    with rawpy.imread(str(path)) as raw:
        rgb = raw.postprocess(
            half_size=False,
            use_camera_wb=True,
            no_auto_bright=False,
            output_bps=8,
        )
        return Image.fromarray(rgb).convert("RGB")


def _apply_libraw_flip(img: Image.Image, flip: int) -> Image.Image:
    """Apply LibRaw orientation flip (3=180°, 5=90° CCW, 6=90° CW) when thumbnail lacks EXIF rotation."""
    if flip == 3:
        return img.transpose(Image.Transpose.ROTATE_180)
    if flip == 5:
        return img.transpose(Image.Transpose.ROTATE_90)
    if flip == 6:
        return img.transpose(Image.Transpose.ROTATE_270)
    return img


def _load_raw_preview(path: Path) -> Image.Image:
    try:
        import rawpy
    except ImportError as exc:
        raise RuntimeError(
            "Loading camera RAW files requires `rawpy`. Install it with `uv sync`."
        ) from exc

    with rawpy.imread(str(path)) as raw:
        flip = int(getattr(getattr(raw, "sizes", None), "flip", 0) or 0)
        try:
            thumb = raw.extract_thumb()
            if thumb.format == rawpy.ThumbFormat.JPEG:
                with Image.open(io.BytesIO(thumb.data)) as img:
                    try:
                        exif_ori = int(img.getexif().get(274, 1) or 1)
                    except Exception:
                        exif_ori = 1
                    img.load()
                    if exif_ori > 1:
                        oriented = ImageOps.exif_transpose(img)
                    else:
                        oriented = _apply_libraw_flip(img, flip)
                    return oriented.convert("RGB")
            if thumb.format == rawpy.ThumbFormat.BITMAP:
                bmp = Image.fromarray(thumb.data).convert("RGB")
                return _apply_libraw_flip(bmp, flip)
        except (
            rawpy.LibRawNoThumbnailError,
            rawpy.LibRawUnsupportedThumbnailError,
            UnidentifiedImageError,
            OSError,
            ValueError,
        ):
            pass

        # Fallback: fast half-size demosaic with camera white balance
        rgb = raw.postprocess(half_size=True, use_camera_wb=True, no_auto_bright=True)
        return Image.fromarray(rgb).convert("RGB")


def _parse_ratio(value: object) -> float | None:
    if value is None:
        return None
    if hasattr(value, "num") and hasattr(value, "den"):
        den = float(value.den)
        return float(value.num) / den if den != 0 else None
    text = str(value).strip()
    if "/" in text:
        parts = text.split("/", 1)
        try:
            den = float(parts[1])
            return float(parts[0]) / den if den != 0 else None
        except ValueError:
            return None
    try:
        return float(text)
    except ValueError:
        return None


def _parse_gps_dms(values: object, ref: str) -> float | None:
    """Convert EXIF GPS [deg, min, sec] sequence and hemisphere ref to decimal degrees."""
    if not isinstance(values, (list, tuple)) or len(values) < 3:
        return None
    deg = _parse_ratio(values[0])
    minutes = _parse_ratio(values[1])
    seconds = _parse_ratio(values[2])
    if deg is None or minutes is None or seconds is None:
        return None
    decimal = deg + (minutes / 60.0) + (seconds / 3600.0)
    if ref.strip().upper() in ("S", "W"):
        decimal = -decimal
    return round(decimal, 6)


def _normalize_exif_datetime(raw_value: str | None) -> str | None:
    if not raw_value:
        return None
    cleaned = raw_value.replace("\x00", "").strip()
    if not cleaned:
        return None
    # EXIF format is typically "YYYY:MM:DD HH:MM:SS" (or ISO with space "YYYY-MM-DD HH:MM:SS")
    m = re.match(
        r"^(\d{4})[:\-](\d{2})[:\-](\d{2})(?:[T\s]+(\d{2}):(\d{2}):(\d{2}))?",
        cleaned,
    )
    if not m:
        return None
    yr, mo, dy, hh, mm, ss = m.groups()
    if yr == "0000" or mo == "00" or dy == "00":
        return None
    iso_str = f"{yr}-{mo}-{dy}T{hh}:{mm}:{ss}" if hh is not None else f"{yr}-{mo}-{dy}"
    try:
        datetime.fromisoformat(iso_str)
    except ValueError:
        return None
    return iso_str


def derive_taken_date(exif_taken_at: str | None, file_mtime: float) -> str:
    """Derive a YYYY-MM-DD date string from EXIF taken_at, falling back to file mtime."""
    if exif_taken_at and len(exif_taken_at) >= 10 and exif_taken_at[4] == "-" and exif_taken_at[7] == "-":
        return exif_taken_at[:10]
    return datetime.fromtimestamp(file_mtime).strftime("%Y-%m-%d")


def _parse_subsec_ms(raw_value: object) -> int | None:
    """Parse EXIF SubSecTimeOriginal (e.g. '7', '71', '718') into milliseconds 0..999."""
    if raw_value is None:
        return None
    digits = re.sub(r"[^0-9]", "", str(raw_value).strip())
    if not digits:
        return None
    ms_str = (digits + "000")[:3]
    try:
        return int(ms_str)
    except ValueError:
        return None


def _parse_positive_int(raw_value: object) -> int | None:
    if raw_value is None:
        return None
    text = str(raw_value).strip()
    m = re.match(r"^(\d+)", text)
    if not m:
        return None
    val = int(m.group(1))
    return val if val > 0 else None


def _extract_burst_tags_from_exifread(tags: dict[str, object]) -> tuple[int | None, str | None, int | None, str | None]:
    """Extract (taken_at_ms, burst_group_id, burst_seq, release_mode) from exifread tag dict.

    Supports:
    - Standard EXIF SubSecTimeOriginal / SubSecTime (millisecond precision)
    - Sony modern Alpha/ZV/FX MakerNote Tag 0x203C (16-byte native BurstUUID + uint16 seq)
      and MakerNote SequenceNumber / ReleaseMode
    - Apple MakerNote Tag 0x000B (BurstUUID)
    - Canon / Nikon / Fujifilm / OM / Panasonic drive-mode & sequence tags where available
    """
    subsec = (
        tags.get("EXIF SubSecTimeOriginal")
        or tags.get("EXIF SubSecTime")
        or tags.get("EXIF SubSecTimeDigitized")
    )
    taken_at_ms = _parse_subsec_ms(subsec)

    burst_group_id: str | None = None
    burst_seq: int | None = None
    release_mode: str | None = None

    rel_tag = (
        tags.get("MakerNote ReleaseMode")
        or tags.get("MakerNote ContinuousDrive")
        or tags.get("MakerNote DriveMode")
        or tags.get("MakerNote ShootingMode")
    )
    if rel_tag is not None:
        rel_txt = str(rel_tag).strip()
        if rel_txt:
            release_mode = rel_txt

    seq_tag = (
        tags.get("MakerNote SequenceNumber")
        or tags.get("MakerNote ShotNumberInContinuousBurst")
        or tags.get("MakerNote SequenceImageNumber")
    )
    if seq_tag is not None:
        burst_seq = _parse_positive_int(seq_tag)

    # Sony native BurstUUID in MakerNote Tag 0x203C: first 16 bytes uniquely identify one shutter burst;
    # bytes [18:20] (little-endian uint16) carry the 1-based frame index inside that burst.
    t203c = tags.get("MakerNote Tag 0x203C")
    if t203c is not None and getattr(t203c, "values", None):
        vals = t203c.values
        if isinstance(vals, (list, tuple, bytes, bytearray)) and len(vals) >= 16:
            try:
                raw_bytes = bytes(int(b) & 0xFF for b in vals[:20])
                uuid_part = raw_bytes[:16]
                # Guard against all-zero / all-0xFF sentinel values
                if any(b != 0x00 for b in uuid_part) and any(b != 0xFF for b in uuid_part):
                    # Sony writes 0x203C for continuous bursts; ignore if explicitly single-shot unless seq > 0
                    is_single_explicit = bool(
                        release_mode and release_mode.lower() in ("normal", "single", "single-frame")
                    )
                    if not is_single_explicit or (burst_seq is not None and burst_seq > 0):
                        burst_group_id = f"sony:{uuid_part.hex()}"
                    if burst_seq is None and len(raw_bytes) >= 20:
                        seq_le = int.from_bytes(raw_bytes[18:20], "little")
                        if 0 < seq_le < 10000:
                            burst_seq = seq_le
            except Exception:
                pass

    # Apple iPhone/iPad BurstUUID (MakerNote Tag 0x000B)
    if burst_group_id is None:
        apple_burst = tags.get("MakerNote Tag 0x000B") or tags.get("MakerNote BurstUUID")
        if apple_burst is not None:
            ab_str = str(apple_burst).strip()
            if len(ab_str) >= 8 and re.match(r"^[0-9A-Fa-f-]+$", ab_str):
                burst_group_id = f"apple:{ab_str.lower()}"

    return taken_at_ms, burst_group_id, burst_seq, release_mode


def extract_burst_exif(path: Path) -> tuple[int | None, str | None, int | None, str | None]:
    """Fast header-only extraction of (taken_at_ms, burst_group_id, burst_seq, release_mode)."""
    try:
        import exifread

        logging.getLogger("exifread").setLevel(logging.ERROR)
        with path.open("rb") as fh:
            tags = exifread.process_file(fh, details=True)
        if tags:
            return _extract_burst_tags_from_exifread(tags)
    except Exception:
        pass
    return None, None, None, None


def extract_exif(path: Path, *, include_makernotes: bool = True) -> ExifMetadata:
    """Extract camera/lens/exposure/GPS and burst-group EXIF metadata for standard images and RAW files.

    When ``include_makernotes=False``, skips slow pure-Python MakerNote/embedded-thumbnail parsing
    (~1ms/file vs ~200ms/file on Sony/Canon RAW) while preserving all standard EXIF fields
    (DateTimeOriginal, SubSecTimeOriginal, camera/lens/exposure, and GPS).
    """
    meta = ExifMetadata()
    try:
        import exifread

        logging.getLogger("exifread").setLevel(logging.ERROR)
        with path.open("rb") as fh:
            tags = exifread.process_file(fh, details=include_makernotes)
        if tags:
            dt = tags.get("EXIF DateTimeOriginal") or tags.get("Image DateTime")
            meta.taken_at = _normalize_exif_datetime(str(dt)) if dt else None
            (
                meta.taken_at_ms,
                meta.burst_group_id,
                meta.burst_seq,
                meta.release_mode,
            ) = _extract_burst_tags_from_exifread(tags)
            make = tags.get("Image Make")
            model = tags.get("Image Model")
            lens = tags.get("EXIF LensModel")
            meta.camera_make = str(make).strip() if make else None
            meta.camera_model = str(model).strip() if model else None
            meta.lens_model = str(lens).strip() if lens else None

            focal = tags.get("EXIF FocalLength")
            if focal and getattr(focal, "values", None):
                val = _parse_ratio(focal.values[0])
                meta.focal_length_mm = round(val, 1) if val is not None else None

            fnum = tags.get("EXIF FNumber")
            if fnum and getattr(fnum, "values", None):
                val = _parse_ratio(fnum.values[0])
                meta.aperture = round(val, 2) if val is not None else None

            exp = tags.get("EXIF ExposureTime")
            meta.shutter_speed = str(exp).strip() if exp else None

            iso = tags.get("EXIF ISOSpeedRatings")
            if iso:
                try:
                    meta.iso = int(str(iso).strip().split()[0])
                except ValueError:
                    pass

            lat_tag = tags.get("GPS GPSLatitude")
            lat_ref = str(tags.get("GPS GPSLatitudeRef") or "N")
            lon_tag = tags.get("GPS GPSLongitude")
            lon_ref = str(tags.get("GPS GPSLongitudeRef") or "E")
            if lat_tag and lon_tag and getattr(lat_tag, "values", None) and getattr(lon_tag, "values", None):
                lat = _parse_gps_dms(lat_tag.values, lat_ref)
                lon = _parse_gps_dms(lon_tag.values, lon_ref)
                if lat is not None and lon is not None:
                    meta.gps_lat = lat
                    meta.gps_lon = lon
    except Exception:
        pass

    return meta


def save_thumbnail(
    image: Image.Image,
    source_path: Path,
    thumbnail_dir: Path,
    max_size: int = 512,
) -> Path:
    """Generate and persist a compact JPEG thumbnail keyed by source path."""
    thumbnail_dir.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha1(str(source_path.resolve()).encode("utf-8")).hexdigest()[:16]
    thumb_path = thumbnail_dir / f"{key}.jpg"

    thumb = image.copy()
    thumb.thumbnail((max_size, max_size), Image.Resampling.LANCZOS)
    thumb.save(thumb_path, format="JPEG", quality=85, optimize=True)
    return thumb_path
