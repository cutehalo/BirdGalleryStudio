"""Song-aesthetic naturalist watermark & gallery frame renderer for BirdGalleryStudio.

Renders high-resolution gallery borders with bird Chinese name, italic Latin scientific name,
vermilion seal stamp, shooting date/location, and EXIF parameters without ever altering original files.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter, QPen

from bird_gallery.image_io import is_raw_file, load_preview_image
from bird_gallery.models import PhotoRecord
from bird_gallery.taxonomy import TaxonomyMapper


@dataclass(frozen=True)
class WatermarkTemplateStyle:
    """Color and geometry palette for a Song-aesthetic or gallery watermark frame."""

    key: str
    label: str
    description: str
    bg_hex: str
    border_hex: str
    inner_line_hex: str
    title_hex: str
    sci_hex: str
    meta_hex: str
    accent_hex: str
    seal_bg_hex: str
    seal_fg_hex: str
    full_bleed_sides: bool = False


WATERMARK_TEMPLATES: dict[str, WatermarkTemplateStyle] = {
    "xuanzhi": WatermarkTemplateStyle(
        key="xuanzhi",
        label="宣纸博物志",
        description="温润宣纸留白画框 · 双细线博物志版式 · 朱砂闲章",
        bg_hex="#F7F3EA",
        border_hex="#DFD6C5",
        inner_line_hex="#CFC4B0",
        title_hex="#23201C",
        sci_hex="#6B6254",
        meta_hex="#5E564A",
        accent_hex="#9C4A32",
        seal_bg_hex="#B5382A",
        seal_fg_hex="#FBF7F0",
        full_bleed_sides=False,
    ),
    "qingci": WatermarkTemplateStyle(
        key="qingci",
        label="青瓷雅笺",
        description="淡雅龙泉青瓷底色 · 翠墨清线 · 雅致图鉴感",
        bg_hex="#EDF4F2",
        border_hex="#C5DBD4",
        inner_line_hex="#ADCBC2",
        title_hex="#17302A",
        sci_hex="#466B62",
        meta_hex="#48665E",
        accent_hex="#2B7A67",
        seal_bg_hex="#A8382B",
        seal_fg_hex="#F7FAF9",
        full_bleed_sides=False,
    ),
    "xuanmo": WatermarkTemplateStyle(
        key="xuanmo",
        label="玄墨暗房",
        description="沉静玄墨展厅边框 · 银霜衬线 · 凸显羽毛光影",
        bg_hex="#13161D",
        border_hex="#2B3242",
        inner_line_hex="#363F52",
        title_hex="#F3F5F8",
        sci_hex="#A2AEC2",
        meta_hex="#94A0B5",
        accent_hex="#52B79A",
        seal_bg_hex="#B83B2D",
        seal_fg_hex="#FFF8F4",
        full_bleed_sides=False,
    ),
    "minimal_bar": WatermarkTemplateStyle(
        key="minimal_bar",
        label="极简底栏",
        description="画面无左右留白 · 底部极简信息条 · 经典相机风格",
        bg_hex="#FAFAFA",
        border_hex="#E5E7EB",
        inner_line_hex="#E5E7EB",
        title_hex="#18181B",
        sci_hex="#71717A",
        meta_hex="#52525B",
        accent_hex="#1F7A65",
        seal_bg_hex="#B5382A",
        seal_fg_hex="#FFFFFF",
        full_bleed_sides=True,
    ),
}

TEMPLATE_ORDER: tuple[str, ...] = ("xuanzhi", "qingci", "xuanmo", "minimal_bar")


@dataclass(slots=True)
class WatermarkOptions:
    """User-configurable options for Song-aesthetic naturalist card rendering."""

    template_key: str = "xuanzhi"
    show_species_cn: bool = True
    show_scientific_name: bool = True
    show_exif: bool = True
    show_date_location: bool = True
    show_seal: bool = True
    seal_text: str = "鸟羽集"
    photographer: str = ""
    margin_scale: float = 1.0  # 0.7 (narrow) .. 1.35 (wide)
    max_output_edge: int = 2400  # 1600 | 2400 | 4096
    output_format: str = "jpg"  # "jpg" | "png"
    jpeg_quality: int = 95
    # Optional per-photo text overrides (used when editing a single photo in dialog)
    override_title: str = ""
    override_scientific: str = ""
    override_exif: str = ""
    override_date_location: str = ""


def format_photo_exif_line(photo: PhotoRecord) -> str:
    """Format concise, publication-grade EXIF text (camera · lens/focal · aperture · shutter · ISO)."""
    parts: list[str] = []
    cam = (photo.exif.camera_model or "").strip()
    if cam:
        parts.append(cam)
    lens = (photo.exif.lens_model or "").strip()
    if lens and len(lens) <= 32:
        parts.append(lens)
    if photo.exif.focal_length_mm:
        focal_txt = f"{photo.exif.focal_length_mm:.0f}mm"
        if focal_txt not in " ".join(parts):
            parts.append(focal_txt)
    if photo.exif.aperture:
        ap = f"{photo.exif.aperture:.1f}".rstrip("0").rstrip(".")
        parts.append(f"f/{ap}")
    if photo.exif.shutter_speed:
        sh = photo.exif.shutter_speed.strip()
        parts.append(sh if sh.endswith("s") else f"{sh}s")
    if photo.exif.iso:
        parts.append(f"ISO {photo.exif.iso}")
    return "  ·  ".join(parts)


def format_photo_date_location_line(photo: PhotoRecord) -> str:
    """Format date + province/city/spot subtitle."""
    parts: list[str] = []
    date_txt = (photo.manual_date or photo.taken_date or "").strip()
    if date_txt:
        parts.append(date_txt)
    loc = photo.display_location.strip()
    if loc:
        parts.append(loc)
    elif photo.location_province or photo.location_city:
        parts.append("·".join(p for p in (photo.location_province, photo.location_city) if p))
    return "  ·  ".join(parts)


def resolve_photo_species_texts(
    photo: PhotoRecord,
    taxonomy: TaxonomyMapper | None = None,
) -> tuple[str, str]:
    """Resolve `(chinese_title, italic_scientific_name)` for a photo record."""
    if not photo.has_assigned_species:
        return ("", "")

    cn_list = [s for s in photo.all_species_cn if s and s != "未知鸟种"]
    disp_cn_parts: list[str] = []
    sci_parts: list[str] = []

    if taxonomy is not None and cn_list:
        for cn in cn_list:
            entry = taxonomy.lookup_by_cn(cn)
            if entry is not None:
                disp_cn_parts.append(entry.common_name_cn or cn)
                if entry.scientific_name:
                    sci_parts.append(entry.scientific_name)
            else:
                disp_cn_parts.append(cn)
    else:
        disp_cn_parts = list(cn_list)
    if not sci_parts and photo.effective_scientific_name:
        sci_parts.append(photo.effective_scientific_name.strip())

    # Deduplicate while preserving order so CN title and Latin name stay aligned with active taxonomy
    unique_cn = list(dict.fromkeys(s for s in disp_cn_parts if s))
    unique_sci = list(dict.fromkeys(s for s in sci_parts if s))
    return (" / ".join(unique_cn), " / ".join(unique_sci))


def _load_source_qimage(path: Path, *, max_edge: int) -> QImage:
    """Decode JPG/PNG/WebP/RAW photo cleanly into an RGB QImage capped to *max_edge*."""
    full_raw = is_raw_file(path) and max_edge >= 3200
    pil_img = load_preview_image(path, max_edge=max_edge, full_raw=full_raw).convert("RGB")
    raw_bytes = pil_img.tobytes("raw", "RGB")
    return QImage(
        raw_bytes,
        pil_img.width,
        pil_img.height,
        pil_img.width * 3,
        QImage.Format.Format_RGB888,
    ).copy()


def _make_serif_font(pixel_size: int, *, bold: bool = False, italic: bool = False) -> QFont:
    font = QFont()
    font.setFamilies(["Songti SC", "STSong", "SimSun", "FangSong", "Noto Serif CJK SC", "Microsoft YaHei UI"])
    font.setPixelSize(max(10, pixel_size))
    font.setWeight(QFont.Weight.Bold if bold else QFont.Weight.Normal)
    font.setItalic(italic)
    return font


def _make_latin_serif_font(pixel_size: int, *, italic: bool = True) -> QFont:
    font = QFont()
    font.setFamilies(["Georgia", "Times New Roman", "Palatino", "STSong", "Serif"])
    font.setPixelSize(max(10, pixel_size))
    font.setItalic(italic)
    return font


def _make_meta_font(pixel_size: int, *, bold: bool = False) -> QFont:
    font = QFont()
    font.setFamilies(["Microsoft YaHei UI", "PingFang SC", "Segoe UI", "Helvetica Neue", "Sans-Serif"])
    font.setPixelSize(max(9, pixel_size))
    font.setWeight(QFont.Weight.DemiBold if bold else QFont.Weight.Normal)
    return font


def _draw_vermilion_seal(
    painter: QPainter,
    rect: QRectF,
    text: str,
    *,
    bg_color: QColor,
    fg_color: QColor,
) -> None:
    """Draw a traditional Chinese vermilion square seal stamp (朱砂方章) for 1–4 characters."""
    clean = "".join(ch for ch in text.strip() if not ch.isspace())[:4]
    if not clean:
        return

    painter.save()
    radius = max(2.0, rect.width() * 0.11)
    painter.setBrush(bg_color)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawRoundedRect(rect, radius, radius)

    # Subtle inner border line inside the vermilion stamp
    inset = max(1.5, rect.width() * 0.08)
    inner = rect.adjusted(inset, inset, -inset, -inset)
    inner_pen = QPen(QColor(fg_color.red(), fg_color.green(), fg_color.blue(), 175), max(1.0, rect.width() * 0.032))
    painter.setPen(inner_pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRoundedRect(inner, max(1.0, radius * 0.65), max(1.0, radius * 0.65))

    painter.setPen(fg_color)
    n = len(clean)
    if n == 1:
        f = _make_serif_font(int(rect.height() * 0.56), bold=True)
        painter.setFont(f)
        painter.drawText(inner, Qt.AlignmentFlag.AlignCenter, clean)
    elif n == 2:
        # Traditional vertical 2-char column
        f = _make_serif_font(int(rect.height() * 0.38), bold=True)
        painter.setFont(f)
        half_h = inner.height() / 2.0
        painter.drawText(QRectF(inner.left(), inner.top(), inner.width(), half_h), Qt.AlignmentFlag.AlignCenter, clean[0])
        painter.drawText(
            QRectF(inner.left(), inner.top() + half_h, inner.width(), half_h),
            Qt.AlignmentFlag.AlignCenter,
            clean[1],
        )
    else:
        # 3 or 4 chars: traditional top-right-to-bottom-left 2x2 grid
        chars = list(clean)
        if len(chars) == 3:
            chars.append("印")
        f = _make_serif_font(int(rect.height() * 0.34), bold=True)
        painter.setFont(f)
        hw = inner.width() / 2.0
        hh = inner.height() / 2.0
        # Classical reading order: top-right, bottom-right, top-left, bottom-left
        cells = [
            (QRectF(inner.left() + hw, inner.top(), hw, hh), chars[0]),
            (QRectF(inner.left() + hw, inner.top() + hh, hw, hh), chars[1]),
            (QRectF(inner.left(), inner.top(), hw, hh), chars[2]),
            (QRectF(inner.left(), inner.top() + hh, hw, hh), chars[3]),
        ]
        for cell_rect, ch in cells:
            painter.drawText(cell_rect, Qt.AlignmentFlag.AlignCenter, ch)
    painter.restore()


def render_watermarked_qimage(
    source_qimg: QImage,
    photo: PhotoRecord,
    options: WatermarkOptions,
    *,
    taxonomy: TaxonomyMapper | None = None,
) -> QImage:
    """Render a framed Song-aesthetic naturalist image card as a high-res `QImage`."""
    if source_qimg.isNull():
        raise ValueError("Source image is empty")

    style = WATERMARK_TEMPLATES.get(options.template_key, WATERMARK_TEMPLATES["xuanzhi"])
    img_w = source_qimg.width()
    img_h = source_qimg.height()
    short_edge = min(img_w, img_h)
    ref_dim = max(480.0, float(max(img_w, img_h)))
    scale_m = min(1.4, max(0.65, float(options.margin_scale)))

    # Resolve texts
    default_cn, default_sci = resolve_photo_species_texts(photo, taxonomy)
    title_cn = (options.override_title or default_cn).strip() if options.show_species_cn else ""
    sci_name = (options.override_scientific or default_sci).strip() if options.show_scientific_name else ""
    exif_line = (options.override_exif or format_photo_exif_line(photo)).strip() if options.show_exif else ""
    date_loc_line = (
        (options.override_date_location or format_photo_date_location_line(photo)).strip()
        if options.show_date_location
        else ""
    )
    if options.photographer.strip():
        credit = f"© {options.photographer.strip()}"
        date_loc_line = f"{date_loc_line}  ·  {credit}" if date_loc_line else credit

    # Compute harmonious frame geometry proportional to image resolution
    if style.full_bleed_sides:
        side_pad = 0
        top_pad = 0
        footer_h = max(68, int(round(short_edge * 0.145 * scale_m)))
        inner_pad_x = max(24, int(round(img_w * 0.038)))
    else:
        side_pad = max(24, int(round(short_edge * 0.055 * scale_m)))
        top_pad = side_pad
        footer_h = max(84, int(round(short_edge * 0.165 * scale_m)))
        inner_pad_x = side_pad

    out_w = img_w + side_pad * 2
    out_h = img_h + top_pad + footer_h

    canvas = QImage(out_w, out_h, QImage.Format.Format_ARGB32_Premultiplied)
    canvas.fill(QColor(style.bg_hex))

    painter = QPainter(canvas)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

    # 1. Outer refined border frame (for non-full-bleed gallery templates)
    if not style.full_bleed_sides:
        outer_margin = max(6.0, side_pad * 0.30)
        outer_rect = QRectF(
            outer_margin,
            outer_margin,
            out_w - outer_margin * 2.0,
            out_h - outer_margin * 2.0,
        )
        pen_outer = QPen(QColor(style.border_hex), max(1.0, ref_dim * 0.0012))
        painter.setPen(pen_outer)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(outer_rect)

    # 2. Draw photograph with crisp hairline mat border
    photo_rect = QRectF(float(side_pad), float(top_pad), float(img_w), float(img_h))
    painter.drawImage(photo_rect, source_qimg)

    if not style.full_bleed_sides:
        photo_pen = QPen(QColor(style.inner_line_hex), max(1.0, ref_dim * 0.0011))
        painter.setPen(photo_pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(photo_rect.adjusted(-0.5, -0.5, 0.5, 0.5))

    # 3. Footer composition (left: bird species & seal; right: EXIF & date/location)
    footer_top = float(top_pad + img_h)
    content_left = float(inner_pad_x)
    content_right = float(out_w - inner_pad_x)
    content_w = max(120.0, content_right - content_left)
    footer_mid_y = footer_top + footer_h * 0.50

    # Typography sizes scaled cleanly to footer height
    title_px = max(16, int(round(footer_h * 0.30)))
    sci_px = max(11, int(round(footer_h * 0.165)))
    meta_px = max(11, int(round(footer_h * 0.155)))
    sub_px = max(10, int(round(footer_h * 0.145)))

    title_font = _make_serif_font(title_px, bold=True)
    sci_font = _make_latin_serif_font(sci_px, italic=True)
    meta_font = _make_meta_font(meta_px, bold=True)
    sub_font = _make_meta_font(sub_px, bold=False)

    # Left block: vermilion seal (optional) + bird Chinese title + italic Latin scientific name
    left_cursor_x = content_left
    seal_text = options.seal_text.strip()
    if options.show_seal and seal_text:
        seal_size = max(24.0, min(footer_h * 0.46, content_w * 0.09))
        seal_rect = QRectF(
            left_cursor_x,
            footer_mid_y - seal_size * 0.5,
            seal_size,
            seal_size,
        )
        _draw_vermilion_seal(
            painter,
            seal_rect,
            seal_text,
            bg_color=QColor(style.seal_bg_hex),
            fg_color=QColor(style.seal_fg_hex),
        )
        left_cursor_x += seal_size + max(10.0, footer_h * 0.13)

    # Fallback to filename only when user wants a Chinese title on an unclassified photo (not when user unchecked both!)
    display_title = title_cn or (
        photo.file_name.rsplit(".", 1)[0]
        if (options.show_species_cn and not sci_name)
        else ""
    )
    left_max_w = max(80.0, content_w * 0.50 - (left_cursor_x - content_left))

    if display_title and sci_name:
        fm_t = QFontMetricsF(title_font)
        fm_s = QFontMetricsF(sci_font)
        gap = max(3.0, footer_h * 0.05)
        total_h = fm_t.height() + gap + fm_s.height()
        y0 = footer_mid_y - total_h * 0.5

        elided_title = fm_t.elidedText(display_title, Qt.TextElideMode.ElideRight, left_max_w)
        elided_sci = fm_s.elidedText(sci_name, Qt.TextElideMode.ElideRight, left_max_w)

        painter.setFont(title_font)
        painter.setPen(QColor(style.title_hex))
        painter.drawText(
            QRectF(left_cursor_x, y0, left_max_w, fm_t.height()),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            elided_title,
        )

        painter.setFont(sci_font)
        painter.setPen(QColor(style.sci_hex))
        painter.drawText(
            QRectF(left_cursor_x, y0 + fm_t.height() + gap, left_max_w, fm_s.height()),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            elided_sci,
        )
    elif display_title:
        fm_t = QFontMetricsF(title_font)
        elided_title = fm_t.elidedText(display_title, Qt.TextElideMode.ElideRight, left_max_w)
        painter.setFont(title_font)
        painter.setPen(QColor(style.title_hex))
        painter.drawText(
            QRectF(left_cursor_x, footer_top, left_max_w, float(footer_h)),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            elided_title,
        )
    elif sci_name:
        fm_s = QFontMetricsF(sci_font)
        elided_sci = fm_s.elidedText(sci_name, Qt.TextElideMode.ElideRight, left_max_w)
        painter.setFont(sci_font)
        painter.setPen(QColor(style.sci_hex))
        painter.drawText(
            QRectF(left_cursor_x, footer_top, left_max_w, float(footer_h)),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            elided_sci,
        )

    # Right block: EXIF line (top) + Date & birding spot (bottom), right-aligned
    right_max_w = max(80.0, content_w * 0.48)
    right_x = content_right - right_max_w

    if exif_line and date_loc_line:
        fm_m = QFontMetricsF(meta_font)
        fm_sub = QFontMetricsF(sub_font)
        gap = max(4.0, footer_h * 0.06)
        total_h = fm_m.height() + gap + fm_sub.height()
        y0 = footer_mid_y - total_h * 0.5

        elided_exif = fm_m.elidedText(exif_line, Qt.TextElideMode.ElideRight, right_max_w)
        elided_dl = fm_sub.elidedText(date_loc_line, Qt.TextElideMode.ElideRight, right_max_w)

        painter.setFont(meta_font)
        painter.setPen(QColor(style.title_hex))
        painter.drawText(
            QRectF(right_x, y0, right_max_w, fm_m.height()),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            elided_exif,
        )

        painter.setFont(sub_font)
        painter.setPen(QColor(style.meta_hex))
        painter.drawText(
            QRectF(right_x, y0 + fm_m.height() + gap, right_max_w, fm_sub.height()),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            elided_dl,
        )
    elif exif_line or date_loc_line:
        single_txt = exif_line or date_loc_line
        f_use = meta_font if exif_line else sub_font
        fm_u = QFontMetricsF(f_use)
        elided = fm_u.elidedText(single_txt, Qt.TextElideMode.ElideRight, right_max_w)
        painter.setFont(f_use)
        painter.setPen(QColor(style.meta_hex))
        painter.drawText(
            QRectF(right_x, footer_top, right_max_w, float(footer_h)),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            elided,
        )

    painter.end()
    return canvas


def export_watermarked_photo(
    photo: PhotoRecord,
    dest_path: str | Path,
    options: WatermarkOptions,
    *,
    taxonomy: TaxonomyMapper | None = None,
) -> Path:
    """Load *photo*, render Song-aesthetic watermark frame, and save non-destructively to *dest_path*."""
    src_path = Path(photo.file_path)
    if not src_path.is_file():
        raise FileNotFoundError(f"原图文件不存在: {src_path}")

    out_path = Path(dest_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    source_qimg = _load_source_qimage(src_path, max_edge=max(800, int(options.max_output_edge)))
    framed = render_watermarked_qimage(source_qimg, photo, options, taxonomy=taxonomy)

    fmt = options.output_format.lower().strip()
    if fmt == "png" or out_path.suffix.lower() == ".png":
        ok = framed.save(str(out_path), "PNG")
    else:
        ok = framed.convertToFormat(QImage.Format.Format_RGB888).save(
            str(out_path),
            "JPEG",
            int(min(100, max(60, options.jpeg_quality))),
        )
    if not ok:
        raise OSError(f"无法保存水印图片至: {out_path}")
    return out_path


def batch_export_watermarked_photos(
    photos: list[PhotoRecord],
    output_dir: str | Path,
    options: WatermarkOptions,
    *,
    taxonomy: TaxonomyMapper | None = None,
    on_progress: Callable[[int, int, str], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> tuple[list[Path], list[tuple[str, str]]]:
    """Batch-export framed watermark images for multiple photos into *output_dir*."""
    out_root = Path(output_dir)
    out_root.mkdir(parents=True, exist_ok=True)
    ext = ".png" if options.output_format.lower().strip() == "png" else ".jpg"
    exported: list[Path] = []
    errors: list[tuple[str, str]] = []
    total = len(photos)

    # Clear single-photo text overrides during batch export so each photo uses its own metadata
    batch_opts = WatermarkOptions(
        template_key=options.template_key,
        show_species_cn=options.show_species_cn,
        show_scientific_name=options.show_scientific_name,
        show_exif=options.show_exif,
        show_date_location=options.show_date_location,
        show_seal=options.show_seal,
        seal_text=options.seal_text,
        photographer=options.photographer,
        margin_scale=options.margin_scale,
        max_output_edge=options.max_output_edge,
        output_format=options.output_format,
        jpeg_quality=options.jpeg_quality,
    )

    for idx, photo in enumerate(photos, start=1):
        if should_cancel is not None and should_cancel():
            break
        stem = Path(photo.file_name).stem
        sp_prefix = ""
        if photo.has_assigned_species and photo.all_species_cn:
            safe_sp = "".join(c for c in photo.all_species_cn[0] if c not in r'\/:*?"<>|').strip()
            if safe_sp:
                sp_prefix = f"{safe_sp}_"
        candidate = out_root / f"{sp_prefix}{stem}_博物志{ext}"
        dedup_n = 2
        while candidate.exists():
            candidate = out_root / f"{sp_prefix}{stem}_博物志_{dedup_n}{ext}"
            dedup_n += 1

        try:
            saved = export_watermarked_photo(photo, candidate, batch_opts, taxonomy=taxonomy)
            exported.append(saved)
            if on_progress is not None:
                on_progress(idx, total, f"已导出 [{idx}/{total}] {saved.name}")
        except Exception as exc:
            errors.append((photo.file_name, str(exc)))
            if on_progress is not None:
                on_progress(idx, total, f"导出失败 [{idx}/{total}] {photo.file_name}")

    return (exported, errors)
