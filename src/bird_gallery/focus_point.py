"""Pure-Python multi-brand camera AF focus point extractor (zero external tools).

Reads EXIF / MakerNote focus point metadata directly from camera-original RAW & JPEG
headers (reading only header bytes, never decoding full pixel buffers — typically < 2 ms):

- Sony    (ARW / JPG): MakerNote 0x2027 FocusLocation, fallback 0x201D FlexibleSpotPosition
- Canon   (CR3 / CR2 / JPG): MakerNote 0x0038 AFInfo3 & 0x0026 AFInfo2 (including CR3 ISO-BMFF CMT3)
- Nikon   (NEF / JPG): MakerNote 0x00B7 AFInfo2 (Z-series v0200 / v0300 / v0301)
- Fujifilm(RAF / JPG): MakerNote 0x1023 FocusPixel (including RAF embedded JPEG header)
- Olympus / OM System (ORF / JPG): CameraSettings Sub-IFD 0x0308 AFPointSelected
- Panasonic / Lumix   (RW2 / JPG): MakerNote 0x004D AFPointPosition

All returned coordinates are normalized to [0.0, 1.0] in the EXIF-oriented display frame
(matching PIL ``ImageOps.exif_transpose``), so overlays align identically for portrait &
landscape shots across Fit-to-Window and 1:1 physical zoom.
"""

from __future__ import annotations

import os
import struct
from dataclasses import dataclass
from pathlib import Path

SHOW_FOCUS_POINT_SETTING_KEY = "loupe_show_focus_point"
FOCUS_POINT_STYLE_SETTING_KEY = "loupe_focus_point_style"
FOCUS_POINT_SIZE_SETTING_KEY = "loupe_focus_point_size"

FOCUS_STYLE_AUTO = "auto"
FOCUS_STYLE_SONY = "sony"
FOCUS_STYLE_NIKON = "nikon"
FOCUS_STYLE_CANON = "canon"
VALID_FOCUS_STYLES = (FOCUS_STYLE_AUTO, FOCUS_STYLE_SONY, FOCUS_STYLE_NIKON, FOCUS_STYLE_CANON)

FOCUS_SIZE_SMALL = "small"
FOCUS_SIZE_MEDIUM = "medium"
FOCUS_SIZE_LARGE = "large"
FOCUS_SIZE_MULTIPLIERS: dict[str, float] = {
    FOCUS_SIZE_SMALL: 0.40,
    FOCUS_SIZE_MEDIUM: 0.64,
    FOCUS_SIZE_LARGE: 0.95,
}


def normalize_focus_point_style(value: str | None) -> str:
    raw = (value or FOCUS_STYLE_AUTO).strip().lower()
    return raw if raw in VALID_FOCUS_STYLES else FOCUS_STYLE_AUTO


def normalize_focus_point_size(value: str | None) -> str:
    raw = (value or FOCUS_SIZE_SMALL).strip().lower()
    return raw if raw in FOCUS_SIZE_MULTIPLIERS else FOCUS_SIZE_SMALL


def resolve_focus_brand_style(style: str | None, brand: str | None) -> str:
    """Resolve 'auto' to camera brand style ('sony' | 'nikon' | 'canon'), or keep explicit style."""
    norm = normalize_focus_point_style(style)
    if norm != FOCUS_STYLE_AUTO:
        return norm
    b = (brand or "").strip().upper()
    if "NIKON" in b:
        return FOCUS_STYLE_NIKON
    if "CANON" in b:
        return FOCUS_STYLE_CANON
    return FOCUS_STYLE_SONY

_TIFF_TYPE_SIZES: dict[int, int] = {
    1: 1,   # BYTE
    2: 1,   # ASCII
    3: 2,   # SHORT
    4: 4,   # LONG
    5: 8,   # RATIONAL
    6: 1,   # SBYTE
    7: 1,   # UNDEFINED
    8: 2,   # SSHORT
    9: 4,   # SLONG
    10: 8,  # SRATIONAL
    11: 4,  # FLOAT
    12: 8,  # DOUBLE
}

_CANON_CR3_UUID = bytes.fromhex("85c0b687820f11e08111f4ce462b6a48")


@dataclass(frozen=True)
class FocusBox:
    """Single normalized AF focus frame in EXIF-oriented display coordinates [0..1]."""

    nx: float  # center X in [0, 1]
    ny: float  # center Y in [0, 1]
    nw: float  # width fraction in (0, 1]
    nh: float  # height fraction in (0, 1]
    primary: bool = True


@dataclass(frozen=True)
class FocusPointInfo:
    """Extracted camera AF focus point metadata for a single photo."""

    brand: str
    model: str
    boxes: tuple[FocusBox, ...]
    source_tag: str
    orientation: int = 1


# ---------------- Low-Level Binary / Container Helpers ----------------


def _parse_ifd(
    data: bytes,
    offset: int,
    endian: str,
    *,
    base: int = 0,
    max_entries: int = 512,
) -> dict[int, tuple[int, int, bytes, int]]:
    """Parse one TIFF IFD -> {tag_id: (type_id, count, raw_bytes, raw_val_or_offset)}."""
    if offset < 0 or offset + 2 > len(data):
        return {}
    count = struct.unpack_from(endian + "H", data, offset)[0]
    if count <= 0 or count > max_entries:
        return {}
    tags: dict[int, tuple[int, int, bytes, int]] = {}
    for i in range(count):
        pos = offset + 2 + i * 12
        if pos + 12 > len(data):
            break
        tag, typ, cnt, val_off = struct.unpack_from(endian + "HHII", data, pos)
        elem_sz = _TIFF_TYPE_SIZES.get(typ, 1)
        total_sz = elem_sz * cnt
        if total_sz <= 4:
            raw = data[pos + 8 : pos + 8 + total_sz]
        else:
            start = base + val_off
            if start < 0 or start >= len(data):
                raw = b""
            else:
                # Cap absurdly huge preview blobs (e.g. embedded JPEG preview tag 0x2001)
                raw = data[start : min(len(data), start + min(total_sz, 262_144))]
        tags[tag] = (typ, cnt, raw, val_off)
    return tags


def _unpack_ascii(raw: bytes) -> str:
    return raw.split(b"\x00", 1)[0].decode("latin1", errors="ignore").strip()


def _unpack_ints(typ: int, cnt: int, raw: bytes, endian: str) -> tuple[int, ...]:
    fmts = {1: "B", 3: "H", 4: "I", 6: "b", 8: "h", 9: "i"}
    fmt = fmts.get(typ)
    if not fmt or cnt <= 0:
        return ()
    sz = struct.calcsize(fmt)
    n = min(cnt, len(raw) // sz)
    if n <= 0:
        return ()
    return struct.unpack_from(endian + fmt * n, raw, 0)


def _unpack_rationals(typ: int, cnt: int, raw: bytes, endian: str) -> list[float]:
    if typ not in (5, 10) or cnt <= 0:
        return []
    fmt = "II" if typ == 5 else "ii"
    n = min(cnt, len(raw) // 8)
    out: list[float] = []
    for i in range(n):
        num, den = struct.unpack_from(endian + fmt, raw, i * 8)
        out.append(float(num) / float(den) if den else 0.0)
    return out


def _extract_jpeg_exif_tiff(buf: bytes) -> bytes | None:
    """Locate APP1 'Exif\\0\\0' payload inside a JPEG byte buffer and return its TIFF slice."""
    if len(buf) < 4 or buf[:2] != b"\xff\xd8":
        return None
    pos = 2
    n = len(buf)
    while pos + 4 <= n:
        if buf[pos] != 0xFF:
            pos += 1
            continue
        while pos < n and buf[pos] == 0xFF:
            pos += 1
        if pos >= n:
            break
        marker = buf[pos]
        pos += 1
        if marker in (0xD8, 0xD9, 0x01) or (0xD0 <= marker <= 0xD7):
            continue
        if marker == 0xDA:  # Start of Scan (image payload)
            break
        if pos + 2 > n:
            break
        seg_len = struct.unpack_from(">H", buf, pos)[0]
        if seg_len < 2 or pos + seg_len > n:
            break
        seg_data = buf[pos + 2 : pos + seg_len]
        if marker == 0xE1 and seg_data.startswith(b"Exif\x00\x00"):
            return seg_data[6:]
        pos += seg_len
    return None


def _parse_tiff_root(tiff: bytes) -> tuple[str, dict, dict] | None:
    """Parse (endian, ifd0_tags, exif_tags) from a standard TIFF header."""
    if len(tiff) < 8:
        return None
    if tiff[:2] == b"II":
        endian = "<"
    elif tiff[:2] == b"MM":
        endian = ">"
    else:
        return None
    magic = struct.unpack_from(endian + "H", tiff, 2)[0]
    # Standard TIFF = 42, Olympus ORF = 0x4F52 / 0x5352, Panasonic RW2 = 85 (0x0055)
    if magic not in (42, 0x0055, 0x4F52, 0x5352):
        return None
    ifd0_off = struct.unpack_from(endian + "I", tiff, 4)[0]
    ifd0 = _parse_ifd(tiff, ifd0_off, endian, base=0)
    if not ifd0:
        return None
    exif: dict = {}
    if 0x8769 in ifd0:
        exif_off = ifd0[0x8769][3]
        exif = _parse_ifd(tiff, exif_off, endian, base=0)
    return endian, ifd0, exif


def _iter_isobmff_boxes(buf: bytes, start: int, end: int):
    pos = start
    while pos + 8 <= end:
        size, btype = struct.unpack_from(">I4s", buf, pos)
        hdr = 8
        if size == 1 and pos + 16 <= end:
            size = struct.unpack_from(">Q", buf, pos + 8)[0]
            hdr = 16
        elif size == 0:
            size = end - pos
        if size < hdr or pos + size > end:
            break
        yield btype, pos + hdr, pos + size
        pos += size


def _extract_cr3_sections(path: Path) -> tuple[bytes | None, bytes | None, bytes | None]:
    """Read Canon CR3 ISO-BMFF CMT1 (IFD0), CMT2 (Exif), CMT3 (MakerNote) TIFF blobs."""
    with path.open("rb") as f:
        head = f.read(2 * 1024 * 1024)
    if len(head) < 24 or head[4:8] != b"ftyp":
        return None, None, None
    cmt1 = cmt2 = cmt3 = None
    for btype, bstart, bend in _iter_isobmff_boxes(head, 0, len(head)):
        if btype != b"moov":
            continue
        for ctype, cstart, cend in _iter_isobmff_boxes(head, bstart, bend):
            if ctype == b"uuid" and cend - cstart >= 16 and head[cstart : cstart + 16] == _CANON_CR3_UUID:
                for stype, sstart, send in _iter_isobmff_boxes(head, cstart + 16, cend):
                    if stype == b"CMT1":
                        cmt1 = head[sstart:send]
                    elif stype == b"CMT2":
                        cmt2 = head[sstart:send]
                    elif stype == b"CMT3":
                        cmt3 = head[sstart:send]
    return cmt1, cmt2, cmt3


# ---------------- Orientation Transform ----------------


def apply_exif_orientation(box: FocusBox, orientation: int) -> FocusBox:
    """Transform normalized sensor-space box to match PIL ImageOps.exif_transpose(orientation)."""
    nx, ny, nw, nh = box.nx, box.ny, box.nw, box.nh
    if orientation == 2:      # Flip horizontal
        nx = 1.0 - nx
    elif orientation == 3:    # Rotate 180
        nx, ny = 1.0 - nx, 1.0 - ny
    elif orientation == 4:    # Flip vertical
        ny = 1.0 - ny
    elif orientation == 5:    # Transpose
        nx, ny, nw, nh = ny, nx, nh, nw
    elif orientation == 6:    # Rotate 90 CW (portrait right-side-up)
        nx, ny, nw, nh = 1.0 - ny, nx, nh, nw
    elif orientation == 7:    # Transverse
        nx, ny, nw, nh = 1.0 - ny, 1.0 - nx, nh, nw
    elif orientation == 8:    # Rotate 270 CW / 90 CCW
        nx, ny, nw, nh = ny, 1.0 - nx, nh, nw

    return FocusBox(
        nx=max(0.0, min(1.0, nx)),
        ny=max(0.0, min(1.0, ny)),
        nw=max(0.012, min(0.5, nw)),
        nh=max(0.012, min(0.5, nh)),
        primary=box.primary,
    )


def _clamp_box(nx: float, ny: float, nw: float, nh: float, primary: bool = True) -> FocusBox | None:
    if not (0.0 <= nx <= 1.0 and 0.0 <= ny <= 1.0):
        return None
    return FocusBox(
        nx=nx,
        ny=ny,
        nw=max(0.008, min(0.40, nw)),
        nh=max(0.008, min(0.45, nh)),
        primary=primary,
    )


# ---------------- Brand-Specific AF Decoders ----------------


def _parse_sony_focus(
    tiff: bytes,
    endian: str,
    exif: dict,
    model: str,
    orientation: int,
) -> FocusPointInfo | None:
    if 0x927C not in exif:
        return None
    _, _, mn_raw, mn_off = exif[0x927C]
    mn_start = mn_off + 12 if mn_raw.startswith(b"SONY DSC") else mn_off
    mn = _parse_ifd(tiff, mn_start, endian, base=0)
    if not mn:
        return None

    # Primary Sony mirrorless tag: 0x2027 FocusLocation = (ref_w, ref_h, fx, fy)
    if 0x2027 in mn:
        typ, cnt, raw, _ = mn[0x2027]
        vals = _unpack_ints(typ, cnt, raw, endian)
        if len(vals) >= 4 and vals[0] > 0 and vals[1] > 0:
            ref_w, ref_h, fx, fy = vals[0], vals[1], vals[2], vals[3]
            if 0 <= fx <= ref_w and 0 <= fy <= ref_h:
                aspect = ref_w / float(ref_h)
                # Compact Sony Spot AF base square (~3.6% width; with default 'small' -> ~2.2% tight box)
                nw = 0.036
                nh = nw * aspect
                box = _clamp_box(fx / float(ref_w), fy / float(ref_h), nw, nh, primary=True)
                if box is not None:
                    return FocusPointInfo(
                        brand="SONY",
                        model=model,
                        boxes=(apply_exif_orientation(box, orientation),),
                        source_tag="Sony:FocusLocation",
                        orientation=orientation,
                    )

    # Fallback for older Sony cameras: 0x201D FlexibleSpotPosition = (fx, fy) in 0..1000 / 0..640
    if 0x201D in mn:
        typ, cnt, raw, _ = mn[0x201D]
        vals = _unpack_ints(typ, cnt, raw, endian)
        if len(vals) >= 2 and (vals[0] > 0 or vals[1] > 0):
            # Older Sony NEX/A7 stores FlexibleSpotPosition on a 640x480 or 1000x1000 grid
            fx, fy = vals[0], vals[1]
            if fx <= 640 and fy <= 480:
                nx, ny = fx / 640.0, fy / 480.0
            elif fx <= 1000 and fy <= 1000:
                nx, ny = fx / 1000.0, fy / 1000.0
            else:
                nx, ny = -1.0, -1.0
            box = _clamp_box(nx, ny, 0.050, 0.072, primary=True)
            if box is not None:
                return FocusPointInfo(
                    brand="SONY",
                    model=model,
                    boxes=(apply_exif_orientation(box, orientation),),
                    source_tag="Sony:FlexibleSpotPosition",
                    orientation=orientation,
                )
    return None


def _decode_canon_afinfo(raw: bytes, endian: str, model: str, orientation: int, tag_name: str) -> FocusPointInfo | None:
    """Decode Canon AFInfo2 (0x0026) or AFInfo3 (0x0038) int16 array."""
    if len(raw) < 24:
        return None
    count = len(raw) // 2
    vals_u = struct.unpack_from(endian + "H" * count, raw, 0)
    vals_s = struct.unpack_from(endian + "h" * count, raw, 0)

    num_pts = vals_u[2]
    valid_pts = vals_u[3]
    af_img_w = vals_u[6]
    af_img_h = vals_u[7]
    if num_pts <= 0 or num_pts > 400 or valid_pts <= 0 or af_img_w <= 0 or af_img_h <= 0:
        return None
    valid_pts = min(valid_pts, num_pts)

    # Offsets in uint16 words:
    # 8 .. 8+N: AFAreaWidths
    # 8+N .. 8+2N: AFAreaHeights
    # 8+2N .. 8+3N: AFAreaXPositions (signed, origin = image center, +right)
    # 8+3N .. 8+4N: AFAreaYPositions (signed, origin = image center, +up)
    w_off = 8
    h_off = w_off + num_pts
    x_off = h_off + num_pts
    y_off = x_off + num_pts
    mask_words = (num_pts + 15) // 16
    in_focus_off = y_off + num_pts
    selected_off = in_focus_off + mask_words
    primary_off = selected_off + mask_words

    if in_focus_off + mask_words > count:
        return None

    in_focus_indices: list[int] = []
    for pt_idx in range(valid_pts):
        word = vals_u[in_focus_off + (pt_idx // 16)]
        if word & (1 << (pt_idx % 16)):
            in_focus_indices.append(pt_idx)

    # Fall back to selected AF points if in-focus mask is empty
    if not in_focus_indices and selected_off + mask_words <= count:
        for pt_idx in range(valid_pts):
            word = vals_u[selected_off + (pt_idx // 16)]
            if word & (1 << (pt_idx % 16)):
                in_focus_indices.append(pt_idx)

    primary_idx = vals_u[primary_off] if primary_off < count else (in_focus_indices[0] if in_focus_indices else -1)
    if not in_focus_indices and 0 <= primary_idx < valid_pts:
        in_focus_indices = [primary_idx]

    boxes: list[FocusBox] = []
    for idx in in_focus_indices[:12]:
        bw = vals_u[w_off + idx] / float(af_img_w)
        bh = vals_u[h_off + idx] / float(af_img_h)
        cx = 0.5 + vals_s[x_off + idx] / float(af_img_w)
        cy = 0.5 - vals_s[y_off + idx] / float(af_img_h)
        b = _clamp_box(cx, cy, bw if bw > 0.005 else 0.042, bh if bh > 0.005 else 0.062, primary=(idx == primary_idx))
        if b is not None:
            boxes.append(apply_exif_orientation(b, orientation))

    if not boxes:
        return None
    return FocusPointInfo(
        brand="CANON",
        model=model,
        boxes=tuple(boxes),
        source_tag=tag_name,
        orientation=orientation,
    )


def _parse_canon_focus(
    tiff: bytes,
    endian: str,
    mn: dict,
    model: str,
    orientation: int,
) -> FocusPointInfo | None:
    for tag_id, tag_name in ((0x0038, "Canon:AFInfo3"), (0x0026, "Canon:AFInfo2")):
        if tag_id in mn:
            _, _, raw, _ = mn[tag_id]
            res = _decode_canon_afinfo(raw, endian, model, orientation, tag_name)
            if res is not None:
                return res
    return None


def _parse_nikon_focus(
    tiff: bytes,
    endian: str,
    exif: dict,
    model: str,
    orientation: int,
) -> FocusPointInfo | None:
    if 0x927C not in exif:
        return None
    _, _, mn_raw, mn_off = exif[0x927C]
    # Modern Nikon MakerNote embeds a full mini-TIFF starting 10 bytes after 'Nikon\0\x02...'
    if mn_raw.startswith(b"Nikon\x00") and len(mn_raw) > 18:
        sub_buf = mn_raw[10:]
        sub_root = _parse_tiff_root(sub_buf)
        if sub_root is None:
            return None
        mn_endian, mn, _ = sub_root
    else:
        mn_endian = endian
        mn = _parse_ifd(tiff, mn_off, endian, base=0)

    if 0x00B7 not in mn:
        return None
    _, _, raw, _ = mn[0x00B7]
    if len(raw) < 30:
        return None

    ver = raw[:4]
    # Nikon Z-series AFInfo2 (v0200 / v0300 / v0301): stores exact AFImageW/H + AFArea X/Y/W/H
    # Layout in ExifTool Nikon.pm (AFInfo2Version 0200 / 0300 / 0301):
    #   v0200 (len >= 48): offsets 16,18,20,22,24,26 = AFImageW, AFImageH, AreaX, AreaY, AreaW, AreaH (uint16)
    #   v0300/v0301 (Z8/Z9/Z6III/Z7II, len >= 60): offsets 16,18 = AFImageW, AFImageH; 20,22,24,26 = AreaX, AreaY, AreaW, AreaH
    if ver in (b"0200", b"0300", b"0301") and len(raw) >= 28:
        af_w, af_h, ax, ay, aw, ah = struct.unpack_from(mn_endian + "HHHHHH", raw, 16)
        if af_w >= 100 and af_h >= 100 and 0 <= ax <= af_w and 0 <= ay <= af_h and aw > 0 and ah > 0:
            box = _clamp_box(
                ax / float(af_w),
                ay / float(af_h),
                aw / float(af_w),
                ah / float(af_h),
                primary=True,
            )
            if box is not None:
                return FocusPointInfo(
                    brand="NIKON",
                    model=model,
                    boxes=(apply_exif_orientation(box, orientation),),
                    source_tag=f"Nikon:AFInfo2({ver.decode('ascii', errors='ignore')})",
                    orientation=orientation,
                )
    return None


def _parse_fuji_focus(
    tiff: bytes,
    endian: str,
    exif: dict,
    ifd0: dict,
    model: str,
    orientation: int,
) -> FocusPointInfo | None:
    if 0x927C not in exif:
        return None
    _, _, mn_raw, _ = exif[0x927C]
    if not mn_raw.startswith(b"FUJIFILM") or len(mn_raw) < 16:
        return None
    ifd_off = struct.unpack_from("<I", mn_raw, 8)[0]
    mn = _parse_ifd(mn_raw, ifd_off, "<", base=0)
    if 0x1023 not in mn:
        return None
    vals = _unpack_ints(mn[0x1023][0], mn[0x1023][1], mn[0x1023][2], "<")
    if len(vals) < 2:
        return None
    fx, fy = vals[0], vals[1]
    img_w = _unpack_ints(*exif[0xA002][:3], endian)[0] if 0xA002 in exif else 0
    img_h = _unpack_ints(*exif[0xA003][:3], endian)[0] if 0xA003 in exif else 0
    if img_w <= 0 and 0x0100 in ifd0:
        img_w = _unpack_ints(*ifd0[0x0100][:3], endian)[0]
    if img_h <= 0 and 0x0101 in ifd0:
        img_h = _unpack_ints(*ifd0[0x0101][:3], endian)[0]
    if img_w <= 0 or img_h <= 0 or fx > img_w or fy > img_h:
        return None
    box = _clamp_box(fx / float(img_w), fy / float(img_h), 0.046, 0.046 * (img_w / float(img_h)), primary=True)
    if box is None:
        return None
    return FocusPointInfo(
        brand="FUJIFILM",
        model=model,
        boxes=(apply_exif_orientation(box, orientation),),
        source_tag="Fujifilm:FocusPixel",
        orientation=orientation,
    )


def _parse_olympus_focus(
    tiff: bytes,
    endian: str,
    exif: dict,
    model: str,
    orientation: int,
) -> FocusPointInfo | None:
    if 0x927C not in exif:
        return None
    _, _, mn_raw, mn_off = exif[0x927C]
    if mn_raw.startswith(b"OLYMPUS\x00"):
        base = mn_off
        mn = _parse_ifd(tiff, mn_off + 12, endian, base=base)
    elif mn_raw.startswith(b"OLYMP\x00"):
        base = 0
        mn = _parse_ifd(tiff, mn_off + 8, endian, base=base)
    else:
        return None
    if 0x2020 not in mn:
        return None
    cs_off = mn[0x2020][3]
    cs = _parse_ifd(tiff, base + cs_off, endian, base=base)
    if 0x0308 not in cs:
        return None
    rats = _unpack_rationals(cs[0x0308][0], cs[0x0308][1], cs[0x0308][2], endian)
    if len(rats) >= 2 and 0.0 <= rats[0] <= 1.0 and 0.0 <= rats[1] <= 1.0:
        box = _clamp_box(rats[0], rats[1], 0.048, 0.064, primary=True)
        if box is not None:
            return FocusPointInfo(
                brand="OLYMPUS",
                model=model,
                boxes=(apply_exif_orientation(box, orientation),),
                source_tag="Olympus:AFPointSelected",
                orientation=orientation,
            )
    return None


def _parse_panasonic_focus(
    tiff: bytes,
    endian: str,
    exif: dict,
    model: str,
    orientation: int,
) -> FocusPointInfo | None:
    if 0x927C not in exif:
        return None
    _, _, mn_raw, mn_off = exif[0x927C]
    if not mn_raw.startswith(b"Panasonic\x00\x00\x00"):
        return None
    mn = _parse_ifd(tiff, mn_off + 12, endian, base=0)
    if 0x004D not in mn:
        return None
    rats = _unpack_rationals(mn[0x004D][0], mn[0x004D][1], mn[0x004D][2], endian)
    if len(rats) >= 2 and 0.0 <= rats[0] <= 1.0 and 0.0 <= rats[1] <= 1.0:
        box = _clamp_box(rats[0], rats[1], 0.048, 0.064, primary=True)
        if box is not None:
            return FocusPointInfo(
                brand="PANASONIC",
                model=model,
                boxes=(apply_exif_orientation(box, orientation),),
                source_tag="Panasonic:AFPointPosition",
                orientation=orientation,
            )
    return None


# ---------------- Public Entrypoint ----------------


def extract_focus_points(file_path: str | Path) -> FocusPointInfo | None:
    """Extract normalized camera AF focus box(es) from a RAW or JPEG file, or None if unavailable."""
    path = Path(file_path)
    if not path.is_file():
        return None
    ext = path.suffix.lower()

    try:
        # 1. Canon CR3 (ISO-BMFF container with CMT1/CMT2/CMT3 TIFF boxes)
        if ext == ".cr3":
            cmt1, _cmt2, cmt3 = _extract_cr3_sections(path)
            if not cmt1 or not cmt3:
                return None
            r1 = _parse_tiff_root(cmt1)
            r3 = _parse_tiff_root(cmt3)
            if r1 is None or r3 is None:
                return None
            e1, ifd0, _ = r1
            e3, mn, _ = r3
            model = _unpack_ascii(ifd0[0x0110][2]) if 0x0110 in ifd0 else "Canon"
            orient = _unpack_ints(*ifd0[0x0112][:3], e1)[0] if 0x0112 in ifd0 else 1
            return _parse_canon_focus(cmt3, e3, mn, model, orient)

        # 2. Fujifilm RAF (reads embedded JPEG header directly from RAF offset table)
        if ext == ".raf":
            with path.open("rb") as f:
                raf_hdr = f.read(160)
                if len(raf_hdr) < 92 or not raf_hdr.startswith(b"FUJIFILMCCD-RAW"):
                    return None
                jpg_off, jpg_len = struct.unpack_from(">II", raf_hdr, 84)
                f.seek(jpg_off)
                buf = f.read(min(jpg_len, 256 * 1024))
            tiff = _extract_jpeg_exif_tiff(buf)
        elif ext in (".jpg", ".jpeg"):
            with path.open("rb") as f:
                buf = f.read(256 * 1024)
            tiff = _extract_jpeg_exif_tiff(buf)
        elif ext in (".arw", ".nef", ".cr2", ".dng", ".orf", ".rw2", ".tif", ".tiff", ".pef", ".srw"):
            with path.open("rb") as f:
                tiff = f.read(1024 * 1024)
        else:
            return None

        if not tiff:
            return None
        parsed = _parse_tiff_root(tiff)
        if parsed is None:
            return None
        endian, ifd0, exif = parsed
        make = _unpack_ascii(ifd0[0x010F][2]).upper() if 0x010F in ifd0 else ""
        model = _unpack_ascii(ifd0[0x0110][2]) if 0x0110 in ifd0 else make
        orient = _unpack_ints(*ifd0[0x0112][:3], endian)[0] if 0x0112 in ifd0 else 1

        if "SONY" in make:
            return _parse_sony_focus(tiff, endian, exif, model, orient)
        if "CANON" in make and 0x927C in exif:
            mn = _parse_ifd(tiff, exif[0x927C][3], endian, base=0)
            return _parse_canon_focus(tiff, endian, mn, model, orient)
        if "NIKON" in make:
            return _parse_nikon_focus(tiff, endian, exif, model, orient)
        if "FUJIFILM" in make or "FUJI" in make:
            return _parse_fuji_focus(tiff, endian, exif, ifd0, model, orient)
        if "OLYMPUS" in make or "OM DIGITAL" in make:
            return _parse_olympus_focus(tiff, endian, exif, model, orient)
        if "PANASONIC" in make:
            return _parse_panasonic_focus(tiff, endian, exif, model, orient)
        return None
    except (OSError, struct.error, ValueError, IndexError):
        return None
