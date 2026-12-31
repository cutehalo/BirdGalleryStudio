"""Birding Footprint analytics, Annual Big-Year statistics, and Song-aesthetic 1080x1920 poster renderer."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath, QPen

from bird_gallery.china_regions import (
    format_province_display_name,
    get_city_entry,
    get_province_center,
    infer_province_city,
    normalize_province_name,
)
from bird_gallery.db import GalleryDatabase
from bird_gallery.image_io import load_preview_image
from bird_gallery.paths import resolve_best_preview_path
from bird_gallery.watermark import _draw_vermilion_seal, _make_meta_font, _make_serif_font


@dataclass(frozen=True)
class PosterThemePalette:
    key: str
    label: str
    bg: str
    card_bg: str
    border: str
    accent: str
    accent_soft: str
    title_fg: str
    body_fg: str
    muted_fg: str
    bar_track: str
    seal_bg: str
    seal_fg: str


POSTER_THEMES: dict[str, PosterThemePalette] = {
    "xuanzhi": PosterThemePalette(
        key="xuanzhi",
        label="宣纸博物志",
        bg="#F6F1E6",
        card_bg="#FCF9F2",
        border="#DDD3C0",
        accent="#2A7B68",
        accent_soft="#E2EFEA",
        title_fg="#211D18",
        body_fg="#3C352C",
        muted_fg="#766C5D",
        bar_track="#EAE2D2",
        seal_bg="#B6392B",
        seal_fg="#FBF7F0",
    ),
    "qingci": PosterThemePalette(
        key="qingci",
        label="青瓷雅笺",
        bg="#EBF3F0",
        card_bg="#F6FAF8",
        border="#C2D8D0",
        accent="#206E5C",
        accent_soft="#D7EBE4",
        title_fg="#152E28",
        body_fg="#2B4B43",
        muted_fg="#5B7B73",
        bar_track="#D8E8E2",
        seal_bg="#A8382B",
        seal_fg="#F5FAF8",
    ),
    "songyan": PosterThemePalette(
        key="songyan",
        label="松烟墨绿",
        bg="#141E1C",
        card_bg="#1B2825",
        border="#2B3E3A",
        accent="#4CC9A4",
        accent_soft="#1F3B34",
        title_fg="#F0F5F3",
        body_fg="#C8D8D2",
        muted_fg="#8BA39B",
        bar_track="#233430",
        seal_bg="#B93B2D",
        seal_fg="#FFF8F4",
    ),
    "xuanmo": PosterThemePalette(
        key="xuanmo",
        label="玄墨暗房",
        bg="#11141B",
        card_bg="#191E28",
        border="#2A3244",
        accent="#5CC2A8",
        accent_soft="#1C3030",
        title_fg="#F4F6FA",
        body_fg="#CFD6E3",
        muted_fg="#8E9BB0",
        bar_track="#232A39",
        seal_bg="#B93B2D",
        seal_fg="#FFF8F4",
    ),
}

POSTER_THEME_ORDER: tuple[str, ...] = ("xuanzhi", "qingci", "songyan", "xuanmo")


@dataclass(slots=True)
class ProvinceFootprint:
    province_canon: str
    display_name: str
    lat: float
    lng: float
    species_count: int
    photo_count: int
    cities: list[str] = field(default_factory=list)
    spots: list[str] = field(default_factory=list)
    species_list: list[str] = field(default_factory=list)
    cover_path: str = ""


@dataclass(slots=True)
class SpotFootprint:
    name: str
    province: str
    city: str
    lat: float | None
    lng: float | None
    species_count: int
    photo_count: int
    visit_days: int
    species_list: list[str] = field(default_factory=list)
    cover_path: str = ""


@dataclass(slots=True)
class SpeciesHighlight:
    species_cn: str
    photo_count: int
    first_date: str = ""
    cover_path: str = ""


@dataclass(slots=True)
class MonthlyStat:
    month: int  # 1..12
    species_count: int
    photo_count: int
    outing_days: int


@dataclass(slots=True)
class BirdingReportData:
    year: str | None  # None = All-Time, else e.g. "2026"
    scope_label: str
    available_years: list[str]
    total_species: int
    photographed_species: int
    new_lifers: int
    total_photos: int
    total_checklists: int
    active_days: int
    provinces_count: int
    cities_count: int
    spots_count: int
    provinces: list[ProvinceFootprint] = field(default_factory=list)
    spots: list[SpotFootprint] = field(default_factory=list)
    monthly: list[MonthlyStat] = field(default_factory=list)
    top_species: list[SpeciesHighlight] = field(default_factory=list)
    featured_covers: list[tuple[str, str]] = field(default_factory=list)  # (species_cn, file_path)
    favorite_camera: str = ""
    favorite_lens: str = ""
    favorite_focal_mm: str = ""
    earliest_time: str = ""
    latest_time: str = ""
    busiest_day_summary: str = ""


def _resolve_spot_coords(
    spot_name: str,
    province: str,
    city: str,
    fav_coords: dict[str, tuple[float, float]],
    obs_coords: dict[str, tuple[float, float]],
) -> tuple[float | None, float | None]:
    if spot_name in fav_coords:
        return fav_coords[spot_name]
    if spot_name in obs_coords:
        return obs_coords[spot_name]
    if province and city:
        ce = get_city_entry(province, city)
        if ce is not None:
            return (ce.lat, ce.lng)
    if province:
        pc = get_province_center(province)
        if pc is not None:
            return pc
    return (None, None)


def build_birding_report(
    db: GalleryDatabase,
    year: str | None = None,
    taxonomy=None,
) -> BirdingReportData:
    """Aggregate complete birding footprint & annual Big-Year analytics from SQLite."""
    from bird_gallery.taxonomy import TAXONOMY_STANDARD_AVILIST, TAXONOMY_STANDARD_SETTING_KEY, TaxonomyMapper

    year_filter = (year or "").strip() or None
    if taxonomy is None:
        saved_std = db.get_setting(TAXONOMY_STANDARD_SETTING_KEY, TAXONOMY_STANDARD_AVILIST) or TAXONOMY_STANDARD_AVILIST
        taxonomy = TaxonomyMapper(display_standard=saved_std)

    def _canon_sp(raw_cn: str, raw_sci: str = "") -> str:
        s = (raw_cn or "").strip()
        if not s:
            return ""
        return taxonomy.display_name_for(s, raw_sci) or s

    raw_custom_covers = db.list_species_covers()
    custom_covers: dict[str, int] = {}
    for raw_cov_cn, cov_pid in raw_custom_covers.items():
        ccn = _canon_sp(raw_cov_cn)
        if ccn and (ccn not in custom_covers or raw_cov_cn == ccn):
            custom_covers[ccn] = cov_pid

    # Load all active photos, species links, checklists, and favorite locations
    with db.connect() as conn:
        photo_rows = conn.execute(
            """
            SELECT id, file_path, thumbnail_path, taken_at,
                   COALESCE(NULLIF(manual_date, ''), taken_date, '') AS eff_date,
                   camera_model, lens_model, focal_length_mm,
                   gps_lat, gps_lon, location_name, location_province, location_city,
                   rating, pick_flag, best_sharpness
            FROM photos
            WHERE is_rejected = 0
            """
        ).fetchall()

        ps_rows = conn.execute(
            """
            SELECT ps.photo_id, ps.common_name_cn, ps.scientific_name
            FROM photo_species ps
            JOIN photos p ON p.id = ps.photo_id
            WHERE p.is_rejected = 0 AND ps.common_name_cn != ''
            """
        ).fetchall()

        cl_rows = conn.execute(
            """
            SELECT id, obs_date, location_name, province, city, lat, lng
            FROM birding_checklists
            """
        ).fetchall()

        cli_rows = conn.execute(
            """
            SELECT checklist_id, common_name_cn, scientific_name
            FROM birding_checklist_items
            WHERE common_name_cn != ''
            """
        ).fetchall()

        fav_rows = conn.execute(
            """
            SELECT name, province, city, lat, lng
            FROM favorite_locations
            """
        ).fetchall()

    # Lookup maps
    fav_coords: dict[str, tuple[float, float]] = {}
    fav_admin: dict[str, tuple[str, str]] = {}
    for fr in fav_rows:
        nm = str(fr["name"] or "").strip()
        if not nm:
            continue
        if fr["lat"] is not None and fr["lng"] is not None:
            fav_coords[nm] = (float(fr["lat"]), float(fr["lng"]))
        prov = normalize_province_name(str(fr["province"] or ""))
        city = str(fr["city"] or "").strip()
        if prov or city:
            fav_admin[nm] = (prov, city)

    species_by_photo: dict[int, list[str]] = defaultdict(list)
    for ps in ps_rows:
        csp = _canon_sp(str(ps["common_name_cn"]), str(ps["scientific_name"] or ""))
        if csp and csp not in species_by_photo[int(ps["photo_id"])]:
            species_by_photo[int(ps["photo_id"])].append(csp)

    species_by_cl: dict[int, list[str]] = defaultdict(list)
    for cli in cli_rows:
        csp = _canon_sp(str(cli["common_name_cn"]), str(cli["scientific_name"] or ""))
        if csp and csp not in species_by_cl[int(cli["checklist_id"])]:
            species_by_cl[int(cli["checklist_id"])].append(csp)

    # Discover all years & earliest lifer dates across ALL history
    years_set: set[str] = set()
    earliest_species_date: dict[str, str] = {}
    photo_path_by_id: dict[int, str] = {}

    for pr in photo_rows:
        pid = int(pr["id"])
        best_p = resolve_best_preview_path(pr["thumbnail_path"], pr["file_path"])
        photo_path_by_id[pid] = str(best_p) if best_p is not None else str(pr["file_path"] or "")
        d = str(pr["eff_date"] or "")[:10]
        if len(d) >= 4 and d[:4].isdigit():
            years_set.add(d[:4])
        for sp in species_by_photo.get(pid, ()):
            if d and (sp not in earliest_species_date or d < earliest_species_date[sp]):
                earliest_species_date[sp] = d

    for cr in cl_rows:
        cid = int(cr["id"])
        d = str(cr["obs_date"] or "")[:10]
        if len(d) >= 4 and d[:4].isdigit():
            years_set.add(d[:4])
        for sp in species_by_cl.get(cid, ()):
            if d and (sp not in earliest_species_date or d < earliest_species_date[sp]):
                earliest_species_date[sp] = d

    available_years = sorted(years_set, reverse=True)

    # Filter photos & checklists to requested year (or all-time)
    scoped_photos = [
        pr for pr in photo_rows
        if year_filter is None or str(pr["eff_date"] or "").startswith(year_filter)
    ]
    scoped_cls = [
        cr for cr in cl_rows
        if year_filter is None or str(cr["obs_date"] or "").startswith(year_filter)
    ]

    all_species_in_scope: set[str] = set()
    photo_species_in_scope: set[str] = set()
    active_days_set: set[str] = set()
    day_species: dict[str, set[str]] = defaultdict(set)
    day_photos: Counter[str] = Counter()
    day_spots: dict[str, Counter[str]] = defaultdict(Counter)

    month_species: dict[int, set[str]] = {m: set() for m in range(1, 13)}
    month_photos: Counter[int] = Counter()
    month_days: dict[int, set[str]] = {m: set() for m in range(1, 13)}

    prov_species: dict[str, set[str]] = defaultdict(set)
    prov_photos: Counter[str] = Counter()
    prov_cities: dict[str, set[str]] = defaultdict(set)
    prov_spots: dict[str, set[str]] = defaultdict(set)
    prov_cover: dict[str, tuple[tuple[int, int, float], str]] = {}

    spot_species: dict[str, set[str]] = defaultdict(set)
    spot_photos: Counter[str] = Counter()
    spot_days: dict[str, set[str]] = defaultdict(set)
    spot_admin: dict[str, tuple[str, str]] = {}
    spot_obs_coords: dict[str, tuple[float, float]] = {}
    spot_cover: dict[str, tuple[tuple[int, int, float], str]] = {}

    sp_photo_counts: Counter[str] = Counter()
    sp_best_cover: dict[str, tuple[tuple[int, int, int, float], str]] = {}

    cameras: Counter[str] = Counter()
    lenses: Counter[str] = Counter()
    focals: Counter[int] = Counter()
    shot_times: list[str] = []

    for pr in scoped_photos:
        pid = int(pr["id"])
        cover_candidate = photo_path_by_id.get(pid) or str(pr["file_path"] or "")
        quality_rank = (int(pr["rating"] or 0), int(pr["pick_flag"] or 0), float(pr["best_sharpness"] or 0.0))
        d = str(pr["eff_date"] or "")[:10]
        if len(d) == 10:
            active_days_set.add(d)
            day_photos[d] += 1
            if d[5:7].isdigit():
                m = int(d[5:7])
                if 1 <= m <= 12:
                    month_photos[m] += 1
                    month_days[m].add(d)

        taken_at = str(pr["taken_at"] or "")
        if len(taken_at) >= 16 and taken_at[11:16].replace(":", "").isdigit():
            hhmm = taken_at[11:16]
            if hhmm != "00:00":
                shot_times.append(hhmm)

        cam = str(pr["camera_model"] or "").strip()
        if cam:
            cameras[cam] += 1
        lens = str(pr["lens_model"] or "").strip()
        if lens:
            lenses[lens] += 1
        if pr["focal_length_mm"]:
            try:
                fmm = int(round(float(pr["focal_length_mm"])))
                if fmm > 0:
                    focals[fmm] += 1
            except (TypeError, ValueError):
                pass

        loc_name = str(pr["location_name"] or "").strip()
        prov = normalize_province_name(str(pr["location_province"] or ""))
        city = str(pr["location_city"] or "").strip()
        if not prov and loc_name in fav_admin:
            prov, city = fav_admin[loc_name]
        if not prov and pr["gps_lat"] is not None and pr["gps_lon"] is not None:
            inferred = infer_province_city(float(pr["gps_lat"]), float(pr["gps_lon"]))
            if inferred:
                prov = normalize_province_name(inferred[0])
                city = city or inferred[1]

        if loc_name and pr["gps_lat"] is not None and pr["gps_lon"] is not None:
            spot_obs_coords.setdefault(loc_name, (float(pr["gps_lat"]), float(pr["gps_lon"])))
        if loc_name:
            spot_photos[loc_name] += 1
            if len(d) == 10:
                spot_days[loc_name].add(d)
                day_spots[d][loc_name] += 1
            if prov or city:
                spot_admin.setdefault(loc_name, (prov, city))
            if cover_candidate:
                prev = spot_cover.get(loc_name)
                if prev is None or quality_rank > prev[0]:
                    spot_cover[loc_name] = (quality_rank, cover_candidate)

        if prov:
            prov_photos[prov] += 1
            if city:
                prov_cities[prov].add(city)
            if loc_name:
                prov_spots[prov].add(loc_name)
            if cover_candidate:
                prev = prov_cover.get(prov)
                if prev is None or quality_rank > prev[0]:
                    prov_cover[prov] = (quality_rank, cover_candidate)

        sp_list = species_by_photo.get(pid, ())
        for sp in sp_list:
            all_species_in_scope.add(sp)
            photo_species_in_scope.add(sp)
            sp_photo_counts[sp] += 1
            if len(d) == 10:
                day_species[d].add(sp)
                if d[5:7].isdigit():
                    m = int(d[5:7])
                    if 1 <= m <= 12:
                        month_species[m].add(sp)
            if prov:
                prov_species[prov].add(sp)
            if loc_name:
                spot_species[loc_name].add(sp)

            is_custom = 1 if custom_covers.get(sp) == pid else 0
            sp_rank = (is_custom, quality_rank[0], quality_rank[1], quality_rank[2])
            prev_sp = sp_best_cover.get(sp)
            if cover_candidate and (prev_sp is None or sp_rank > prev_sp[0]):
                sp_best_cover[sp] = (sp_rank, cover_candidate)

    # Merge checklists into footprints, species totals, and outing days
    for cr in scoped_cls:
        cid = int(cr["id"])
        d = str(cr["obs_date"] or "")[:10]
        if len(d) == 10:
            active_days_set.add(d)
            if d[5:7].isdigit():
                m = int(d[5:7])
                if 1 <= m <= 12:
                    month_days[m].add(d)

        loc_name = str(cr["location_name"] or "").strip()
        prov = normalize_province_name(str(cr["province"] or ""))
        city = str(cr["city"] or "").strip()
        if not prov and loc_name in fav_admin:
            prov, city = fav_admin[loc_name]
        if not prov and cr["lat"] is not None and cr["lng"] is not None:
            inferred = infer_province_city(float(cr["lat"]), float(cr["lng"]))
            if inferred:
                prov = normalize_province_name(inferred[0])
                city = city or inferred[1]

        if loc_name and cr["lat"] is not None and cr["lng"] is not None:
            spot_obs_coords.setdefault(loc_name, (float(cr["lat"]), float(cr["lng"])))
        if loc_name:
            if len(d) == 10:
                spot_days[loc_name].add(d)
                day_spots[d][loc_name] += 1
            if prov or city:
                spot_admin.setdefault(loc_name, (prov, city))
        if prov:
            if city:
                prov_cities[prov].add(city)
            if loc_name:
                prov_spots[prov].add(loc_name)

        for sp in species_by_cl.get(cid, ()):
            all_species_in_scope.add(sp)
            if len(d) == 10:
                day_species[d].add(sp)
                if d[5:7].isdigit():
                    m = int(d[5:7])
                    if 1 <= m <= 12:
                        month_species[m].add(sp)
            if prov:
                prov_species[prov].add(sp)
            if loc_name:
                spot_species[loc_name].add(sp)

    # Compute lifers
    if year_filter is None:
        new_lifers = len(all_species_in_scope)
    else:
        new_lifers = sum(
            1
            for sp in all_species_in_scope
            if earliest_species_date.get(sp, "").startswith(year_filter)
        )

    # Assemble province footprints sorted by species_count desc, photo_count desc
    all_provs = set(prov_species.keys()) | set(prov_photos.keys()) | set(prov_spots.keys())
    provinces_out: list[ProvinceFootprint] = []
    all_cities_set: set[tuple[str, str]] = set()
    for p in all_provs:
        center = get_province_center(p) or (35.86, 104.19)
        cities_sorted = sorted(prov_cities.get(p, set()))
        for c in cities_sorted:
            all_cities_set.add((p, c))
        sp_sorted = sorted(prov_species.get(p, set()))
        provinces_out.append(
            ProvinceFootprint(
                province_canon=p,
                display_name=format_province_display_name(p),
                lat=center[0],
                lng=center[1],
                species_count=len(sp_sorted),
                photo_count=int(prov_photos.get(p, 0)),
                cities=cities_sorted,
                spots=sorted(prov_spots.get(p, set())),
                species_list=sp_sorted,
                cover_path=prov_cover[p][1] if p in prov_cover else "",
            )
        )
    provinces_out.sort(key=lambda item: (item.species_count, item.photo_count, item.display_name), reverse=True)

    # Assemble spot footprints
    all_spot_names = set(spot_species.keys()) | set(spot_photos.keys()) | set(spot_days.keys())
    spots_out: list[SpotFootprint] = []
    for sname in all_spot_names:
        prov, city = spot_admin.get(sname, ("", ""))
        lat, lng = _resolve_spot_coords(sname, prov, city, fav_coords, spot_obs_coords)
        sp_sorted = sorted(spot_species.get(sname, set()))
        spots_out.append(
            SpotFootprint(
                name=sname,
                province=prov,
                city=city,
                lat=lat,
                lng=lng,
                species_count=len(sp_sorted),
                photo_count=int(spot_photos.get(sname, 0)),
                visit_days=len(spot_days.get(sname, set())),
                species_list=sp_sorted,
                cover_path=spot_cover[sname][1] if sname in spot_cover else "",
            )
        )
    spots_out.sort(key=lambda item: (item.species_count, item.photo_count, item.visit_days), reverse=True)

    # Monthly stats
    monthly_out = [
        MonthlyStat(
            month=m,
            species_count=len(month_species[m]),
            photo_count=int(month_photos.get(m, 0)),
            outing_days=len(month_days[m]),
        )
        for m in range(1, 13)
    ]

    # Top photographed species & featured covers
    top_species_out: list[SpeciesHighlight] = []
    for sp, cnt in sp_photo_counts.most_common(12):
        cov = sp_best_cover[sp][1] if sp in sp_best_cover else ""
        top_species_out.append(
            SpeciesHighlight(
                species_cn=sp,
                photo_count=cnt,
                first_date=earliest_species_date.get(sp, ""),
                cover_path=cov,
            )
        )

    featured_covers: list[tuple[str, str]] = []
    seen_cov_paths: set[str] = set()
    for item in top_species_out:
        if item.cover_path and Path(item.cover_path).is_file() and item.cover_path not in seen_cov_paths:
            featured_covers.append((item.species_cn, item.cover_path))
            seen_cov_paths.add(item.cover_path)
            if len(featured_covers) >= 6:
                break

    # Busiest day summary
    busiest_summary = ""
    if day_species or day_photos:
        all_days = set(day_species.keys()) | set(day_photos.keys())
        best_day = max(all_days, key=lambda dd: (len(day_species.get(dd, set())), day_photos.get(dd, 0)))
        sp_c = len(day_species.get(best_day, set()))
        ph_c = int(day_photos.get(best_day, 0))
        top_day_spot = day_spots[best_day].most_common(1)[0][0] if day_spots.get(best_day) else ""
        spot_suffix = f" · {top_day_spot}" if top_day_spot else ""
        busiest_summary = f"{best_day}（{sp_c} 种 / {ph_c} 张{spot_suffix}）"

    scope_label = f"{year_filter} 年度观鸟报告" if year_filter else "个人生涯观鸟总览"
    return BirdingReportData(
        year=year_filter,
        scope_label=scope_label,
        available_years=available_years,
        total_species=len(all_species_in_scope),
        photographed_species=len(photo_species_in_scope),
        new_lifers=new_lifers,
        total_photos=len(scoped_photos),
        total_checklists=len(scoped_cls),
        active_days=len(active_days_set),
        provinces_count=len(provinces_out),
        cities_count=len(all_cities_set),
        spots_count=len(spots_out),
        provinces=provinces_out,
        spots=spots_out,
        monthly=monthly_out,
        top_species=top_species_out[:6],
        featured_covers=featured_covers,
        favorite_camera=cameras.most_common(1)[0][0] if cameras else "",
        favorite_lens=lenses.most_common(1)[0][0] if lenses else "",
        favorite_focal_mm=f"{focals.most_common(1)[0][0]}mm" if focals else "",
        earliest_time=min(shot_times) if shot_times else "",
        latest_time=max(shot_times) if shot_times else "",
        busiest_day_summary=busiest_summary,
    )


def _load_thumb_qimage(path_str: str, max_edge: int = 420) -> QImage | None:
    p = Path(path_str)
    if not path_str or not p.is_file():
        return None
    qimg = QImage(str(p))
    if not qimg.isNull():
        if max(qimg.width(), qimg.height()) > max_edge:
            return qimg.scaled(
                max_edge,
                max_edge,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        return qimg
    try:
        pil = load_preview_image(p, max_edge=max_edge).convert("RGB")
        return QImage(pil.tobytes("raw", "RGB"), pil.width, pil.height, pil.width * 3, QImage.Format.Format_RGB888).copy()
    except Exception:
        return None


def _draw_cover_cropped(painter: QPainter, rect: QRectF, qimg: QImage, radius: float = 12.0) -> None:
    """Draw *qimg* center-cropped (aspect-fill) inside rounded *rect*."""
    painter.save()
    clip = QPainterPath()
    clip.addRoundedRect(rect, radius, radius)
    painter.setClipPath(clip)

    iw, ih = float(qimg.width()), float(qimg.height())
    rw, rh = rect.width(), rect.height()
    scale = max(rw / max(1.0, iw), rh / max(1.0, ih))
    dw, dh = iw * scale, ih * scale
    dx = rect.left() + (rw - dw) * 0.5
    dy = rect.top() + (rh - dh) * 0.5
    painter.drawImage(QRectF(dx, dy, dw, dh), qimg)
    painter.restore()


def render_annual_report_poster(
    report: BirdingReportData,
    *,
    theme_key: str = "xuanzhi",
    author_name: str = "",
    seal_text: str = "鸟羽集",
    custom_title: str = "",
) -> QImage:
    """Render a publication-grade 1080x1920 Song-aesthetic annual birding report poster."""
    pal = POSTER_THEMES.get(theme_key, POSTER_THEMES["xuanzhi"])
    W, H = 1080, 1920

    img = QImage(W, H, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(QColor(pal.bg))

    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

    # Outer double hairline Song border
    p.setPen(QPen(QColor(pal.border), 2.0))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(QRectF(28, 28, W - 56, H - 56), 20, 20)
    p.setPen(QPen(QColor(pal.border), 1.0))
    p.drawRoundedRect(QRectF(38, 38, W - 76, H - 76), 14, 14)

    pad_x = 68.0
    content_w = W - pad_x * 2
    y = 78.0

    # ---- 1. Header ----
    title_text = custom_title.strip() or report.scope_label
    p.setFont(_make_serif_font(54, bold=True))
    p.setPen(QColor(pal.title_fg))
    p.drawText(QRectF(pad_x, y, content_w - 110, 68), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, title_text)

    subtitle_parts = ["鸟羽集 · Bird Gallery Studio"]
    if author_name.strip():
        subtitle_parts.append(f"观鸟人：{author_name.strip()}")
    p.setFont(_make_meta_font(22))
    p.setPen(QColor(pal.muted_fg))
    p.drawText(
        QRectF(pad_x, y + 72, content_w - 110, 34),
        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
        "   ·   ".join(subtitle_parts),
    )

    if seal_text.strip():
        _draw_vermilion_seal(
            p,
            QRectF(W - pad_x - 86, y + 6, 86, 86),
            seal_text.strip(),
            bg_color=QColor(pal.seal_bg),
            fg_color=QColor(pal.seal_fg),
        )

    y += 128.0
    p.setPen(QPen(QColor(pal.border), 1.5))
    p.drawLine(int(pad_x), int(y), int(W - pad_x), int(y))
    y += 28.0

    # ---- 2. Four Hero KPI Cards ----
    kpi_items = [
        (str(report.total_species), "记录鸟种", f"实拍 {report.photographed_species} 种"),
        (str(report.new_lifers), "年度加新" if report.year else "生涯鸟种", f"出勤 {report.active_days} 天"),
        (f"{report.provinces_count}", "点亮省份", f"{report.cities_count} 地市 · {report.spots_count} 鸟点"),
        (str(report.total_photos), "收录鸟片", f"{report.total_checklists} 份观鸟报告"),
    ]
    gap = 18.0
    card_w = (content_w - gap * 3) / 4.0
    card_h = 158.0
    for idx, (val, lbl, sub) in enumerate(kpi_items):
        cx = pad_x + idx * (card_w + gap)
        rect = QRectF(cx, y, card_w, card_h)
        p.setBrush(QColor(pal.card_bg))
        p.setPen(QPen(QColor(pal.border), 1.2))
        p.drawRoundedRect(rect, 14, 14)

        p.setFont(_make_serif_font(48, bold=True))
        p.setPen(QColor(pal.accent if idx < 2 else pal.title_fg))
        p.drawText(QRectF(cx + 12, y + 20, card_w - 24, 58), Qt.AlignmentFlag.AlignCenter, val)

        p.setFont(_make_meta_font(20, bold=True))
        p.setPen(QColor(pal.body_fg))
        p.drawText(QRectF(cx + 10, y + 84, card_w - 20, 28), Qt.AlignmentFlag.AlignCenter, lbl)

        p.setFont(_make_meta_font(15))
        p.setPen(QColor(pal.muted_fg))
        fm_s = QFontMetricsF(p.font())
        p.drawText(
            QRectF(cx + 8, y + 116, card_w - 16, 24),
            Qt.AlignmentFlag.AlignCenter,
            fm_s.elidedText(sub, Qt.TextElideMode.ElideRight, card_w - 16),
        )

    y += card_h + 32.0

    # ---- 3. Featured Bird Photo Mosaic (3x2) ----
    p.setFont(_make_serif_font(28, bold=True))
    p.setPen(QColor(pal.title_fg))
    p.drawText(QRectF(pad_x, y, content_w, 38), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "年度羽翼剪影 · 代表鸟片")
    y += 48.0

    mosaic_h = 468.0
    if report.featured_covers:
        cols, rows = 3, 2
        mgap = 16.0
        mw = (content_w - mgap * (cols - 1)) / cols
        mh = (mosaic_h - mgap * (rows - 1)) / rows
        for idx in range(cols * rows):
            r_idx, c_idx = divmod(idx, cols)
            rx = pad_x + c_idx * (mw + mgap)
            ry = y + r_idx * (mh + mgap)
            tile_rect = QRectF(rx, ry, mw, mh)
            p.setBrush(QColor(pal.card_bg))
            p.setPen(QPen(QColor(pal.border), 1.2))
            p.drawRoundedRect(tile_rect, 12, 12)

            if idx < len(report.featured_covers):
                sp_name, fpath = report.featured_covers[idx]
                qimg = _load_thumb_qimage(fpath, max_edge=460)
                if qimg is not None:
                    _draw_cover_cropped(p, tile_rect.adjusted(2, 2, -2, -2), qimg, radius=10.0)
                # Bottom frosted species caption strip
                bar_rect = QRectF(rx + 2, ry + mh - 42, mw - 4, 40)
                p.save()
                bar_clip = QPainterPath()
                bar_clip.addRoundedRect(tile_rect.adjusted(2, 2, -2, -2), 10, 10)
                p.setClipPath(bar_clip)
                p.fillRect(bar_rect, QColor(12, 16, 20, 175))
                p.setFont(_make_meta_font(18, bold=True))
                p.setPen(QColor("#F8FAFC"))
                p.drawText(bar_rect.adjusted(10, 0, -10, 0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, sp_name)
                p.restore()
            else:
                p.setFont(_make_meta_font(17))
                p.setPen(QColor(pal.muted_fg))
                p.drawText(tile_rect, Qt.AlignmentFlag.AlignCenter, "待点亮更多羽影")
    else:
        empty_rect = QRectF(pad_x, y, content_w, mosaic_h)
        p.setBrush(QColor(pal.card_bg))
        p.setPen(QPen(QColor(pal.border), 1.2))
        p.drawRoundedRect(empty_rect, 14, 14)
        p.setFont(_make_meta_font(22))
        p.setPen(QColor(pal.muted_fg))
        p.drawText(empty_rect, Qt.AlignmentFlag.AlignCenter, "导入并归类鸟片后，这里将自动呈现您的代表作品画廊")

    y += mosaic_h + 34.0

    # ---- 4. 12-Month Birding Rhythm Bar Chart ----
    chart_card = QRectF(pad_x, y, content_w, 290.0)
    p.setBrush(QColor(pal.card_bg))
    p.setPen(QPen(QColor(pal.border), 1.2))
    p.drawRoundedRect(chart_card, 16, 16)

    p.setFont(_make_serif_font(25, bold=True))
    p.setPen(QColor(pal.title_fg))
    p.drawText(QRectF(pad_x + 24, y + 18, content_w - 48, 34), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "月度观鸟节律（各月记录鸟种数）")

    max_m_sp = max([1] + [ms.species_count for ms in report.monthly])
    bar_area_x = pad_x + 34
    bar_area_w = content_w - 68
    bar_base_y = y + 236
    bar_max_h = 136.0
    slot_w = bar_area_w / 12.0
    bar_w = min(40.0, slot_w * 0.56)

    for idx, ms in enumerate(report.monthly):
        bx = bar_area_x + idx * slot_w + (slot_w - bar_w) * 0.5
        # Background track
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(pal.bar_track))
        p.drawRoundedRect(QRectF(bx, bar_base_y - bar_max_h, bar_w, bar_max_h), 6, 6)

        if ms.species_count > 0:
            bh = max(10.0, (ms.species_count / float(max_m_sp)) * bar_max_h)
            p.setBrush(QColor(pal.accent))
            p.drawRoundedRect(QRectF(bx, bar_base_y - bh, bar_w, bh), 6, 6)
            p.setFont(_make_meta_font(15, bold=True))
            p.setPen(QColor(pal.title_fg))
            p.drawText(QRectF(bx - 12, bar_base_y - bh - 24, bar_w + 24, 20), Qt.AlignmentFlag.AlignCenter, str(ms.species_count))

        p.setFont(_make_meta_font(16))
        p.setPen(QColor(pal.muted_fg))
        p.drawText(QRectF(bx - 12, bar_base_y + 10, bar_w + 24, 24), Qt.AlignmentFlag.AlignCenter, f"{ms.month}月")

    y += 290.0 + 28.0

    # ---- 5. Dual Insight Cards (Left: Footprints & Top Spots | Right: Gear & Habits) ----
    dual_h = 468.0
    half_gap = 20.0
    half_w = (content_w - half_gap) / 2.0

    # Left Card: Provinces & Top Birding Spots
    left_card = QRectF(pad_x, y, half_w, dual_h)
    p.setBrush(QColor(pal.card_bg))
    p.setPen(QPen(QColor(pal.border), 1.2))
    p.drawRoundedRect(left_card, 16, 16)

    p.setFont(_make_serif_font(25, bold=True))
    p.setPen(QColor(pal.title_fg))
    p.drawText(QRectF(pad_x + 24, y + 20, half_w - 48, 34), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "山河足迹 · 点亮省份与鸟点")

    ly = y + 66.0
    if report.provinces:
        prov_pills = [f"{pr.display_name}({pr.species_count})" for pr in report.provinces[:10]]
        if len(report.provinces) > 10:
            prov_pills.append(f"+{len(report.provinces) - 10} 省")
        p.setFont(_make_meta_font(17, bold=True))
        fm_p = QFontMetricsF(p.font())
        px_cur = pad_x + 24
        max_px = pad_x + half_w - 24
        for pill in prov_pills:
            pw = fm_p.horizontalAdvance(pill) + 22
            if px_cur + pw > max_px:
                px_cur = pad_x + 24
                ly += 38.0
                if ly > y + 195:
                    break
            p.setBrush(QColor(pal.accent_soft))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawRoundedRect(QRectF(px_cur, ly, pw, 30), 15, 15)
            p.setPen(QColor(pal.accent))
            p.drawText(QRectF(px_cur, ly, pw, 30), Qt.AlignmentFlag.AlignCenter, pill)
            px_cur += pw + 8
        ly += 48.0
    else:
        p.setFont(_make_meta_font(18))
        p.setPen(QColor(pal.muted_fg))
        p.drawText(QRectF(pad_x + 24, ly, half_w - 48, 34), Qt.AlignmentFlag.AlignLeft, "暂未记录省市足迹")
        ly += 44.0

    # Top Spots List
    p.setFont(_make_meta_font(18, bold=True))
    p.setPen(QColor(pal.muted_fg))
    p.drawText(QRectF(pad_x + 24, ly, half_w - 48, 28), Qt.AlignmentFlag.AlignLeft, "最常造访的观鸟点")
    ly += 34.0

    for rank, sp_item in enumerate(report.spots[:4], start=1):
        if ly + 38 > y + dual_h - 16:
            break
        p.setFont(_make_meta_font(18, bold=True))
        p.setPen(QColor(pal.body_fg))
        fm_n = QFontMetricsF(p.font())
        name_elided = fm_n.elidedText(f"{rank}. {sp_item.name}", Qt.TextElideMode.ElideRight, half_w - 165)
        p.drawText(QRectF(pad_x + 24, ly, half_w - 160, 32), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, name_elided)

        p.setFont(_make_meta_font(16))
        p.setPen(QColor(pal.accent))
        p.drawText(
            QRectF(pad_x + half_w - 140, ly, 116, 32),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            f"{sp_item.species_count}种 · {sp_item.photo_count}张",
        )
        ly += 40.0

    # Right Card: Equipment & Birding Habits
    rx0 = pad_x + half_w + half_gap
    right_card = QRectF(rx0, y, half_w, dual_h)
    p.setBrush(QColor(pal.card_bg))
    p.setPen(QPen(QColor(pal.border), 1.2))
    p.drawRoundedRect(right_card, 16, 16)

    p.setFont(_make_serif_font(25, bold=True))
    p.setPen(QColor(pal.title_fg))
    p.drawText(QRectF(rx0 + 24, y + 20, half_w - 48, 34), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "观鸟画像 · 装备与光影")

    habit_rows: list[tuple[str, str]] = [
        ("最爱拍的鸟种", f"{report.top_species[0].species_cn}（{report.top_species[0].photo_count} 张）" if report.top_species else "暂无"),
        ("最丰收的一天", report.busiest_day_summary or "暂无"),
        ("主力相机机身", report.favorite_camera or "未读取 EXIF"),
        ("主力长焦镜头", report.favorite_lens or report.favorite_focal_mm or "未读取 EXIF"),
        ("常用拍摄焦段", report.favorite_focal_mm or "未读取 EXIF"),
        (
            "最早 / 最晚出勤",
            f"{report.earliest_time}  ~  {report.latest_time}"
            if (report.earliest_time and report.latest_time)
            else "未读取 EXIF 时刻",
        ),
    ]
    ry = y + 72.0
    for label_txt, val_txt in habit_rows:
        p.setFont(_make_meta_font(15))
        p.setPen(QColor(pal.muted_fg))
        p.drawText(QRectF(rx0 + 24, ry, half_w - 48, 22), Qt.AlignmentFlag.AlignLeft, label_txt)

        p.setFont(_make_meta_font(19, bold=True))
        p.setPen(QColor(pal.body_fg))
        fm_v = QFontMetricsF(p.font())
        p.drawText(
            QRectF(rx0 + 24, ry + 23, half_w - 48, 28),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            fm_v.elidedText(val_txt, Qt.TextElideMode.ElideRight, half_w - 48),
        )
        ry += 62.0

    y += dual_h + 34.0

    # ---- 6. Footer Colophon ----
    p.setPen(QPen(QColor(pal.border), 1.2))
    p.drawLine(int(pad_x), int(y), int(W - pad_x), int(y))
    p.setFont(_make_serif_font(20))
    p.setPen(QColor(pal.muted_fg))
    p.drawText(
        QRectF(pad_x, y + 16, content_w, 34),
        Qt.AlignmentFlag.AlignCenter,
        "由 鸟羽集（Bird Gallery Studio）生成  ·  记录每一次山海与羽翼相逢",
    )

    p.end()
    return img


def export_annual_report_poster(
    report: BirdingReportData,
    dest_path: str | Path,
    *,
    theme_key: str = "xuanzhi",
    author_name: str = "",
    seal_text: str = "鸟羽集",
    custom_title: str = "",
) -> Path:
    """Render and save the 1080x1920 Song-aesthetic annual report poster as PNG or JPEG."""
    out = Path(dest_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    poster = render_annual_report_poster(
        report,
        theme_key=theme_key,
        author_name=author_name,
        seal_text=seal_text,
        custom_title=custom_title,
    )
    if out.suffix.lower() in (".jpg", ".jpeg"):
        ok = poster.convertToFormat(QImage.Format.Format_RGB888).save(str(out), "JPEG", 95)
    else:
        ok = poster.save(str(out), "PNG")
    if not ok:
        raise OSError(f"无法保存年度报告海报至: {out}")
    return out
