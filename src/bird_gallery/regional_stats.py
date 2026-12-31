"""Offline China -> Province -> Prefecture/City birding statistics and simplified vector GeoJSON loader."""

from __future__ import annotations

import gzip
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

from bird_gallery.birdtrace_ai import get_province_species_count
from bird_gallery.china_regions import (
    format_province_display_name,
    infer_province_city,
    normalize_province_name,
)
from bird_gallery.db import GalleryDatabase
from bird_gallery.models import FieldGuideSpeciesCard
from bird_gallery.taxonomy import TaxonomyMapper

_GEO_CACHE: dict[str, object] | None = None

_CITY_SUFFIXES = (
    "特别行政区",
    "土家族苗族自治州",
    "布依族苗族自治州",
    "苗族侗族自治州",
    "哈尼族彝族自治州",
    "壮族苗族自治州",
    "傣族景颇族自治州",
    "傈僳族自治州",
    "白族自治州",
    "藏族羌族自治州",
    "藏族自治州",
    "彝族自治州",
    "朝鲜族自治州",
    "回族自治州",
    "蒙古族自治州",
    "柯尔克孜自治州",
    "哈萨克自治州",
    "傣族自治州",
    "自治州",
    "林区",
    "地区",
    "新区",
    "盟",
    "市",
    "区",
    "县",
    "州",
)


def _resolve_geo_bundle_path() -> Path | None:
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        cand = Path(meipass) / "data" / "china_admin_geo.json.gz"
        if cand.is_file():
            return cand
    repo_cand = Path(__file__).resolve().parents[2] / "data" / "china_admin_geo.json.gz"
    if repo_cand.is_file():
        return repo_cand
    return None


def load_china_admin_geo() -> dict[str, object]:
    """Load bundled offline China + 34-province simplified GeoJSON polygons (cached in RAM)."""
    global _GEO_CACHE
    if _GEO_CACHE is not None:
        return _GEO_CACHE
    path = _resolve_geo_bundle_path()
    data: dict[str, object] = {"china": [], "provinces": {}}
    if path is not None:
        try:
            with gzip.open(path, "rb") as gz:
                loaded = json.loads(gz.read().decode("utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        except (OSError, ValueError, TypeError):
            pass
    _GEO_CACHE = data
    return data


def _strip_city_suffix(name: str) -> str:
    s = (name or "").strip()
    for suf in _CITY_SUFFIXES:
        # Never strip '州' from 2-char city stems like 福州/杭州/广州/泉州 (only from >=3-char like 德宏州)
        if suf == "州" and len(s) <= 2:
            continue
        if len(s) > len(suf) and s.endswith(suf):
            return s[: -len(suf)]
    return s


def match_city_to_geo_name(raw_city: str, geo_city_names: list[str]) -> str:
    """Resolve user/DB city string (e.g. '德宏州', '福州') to the exact GeoJSON feature name."""
    cleaned = (raw_city or "").strip()
    if not cleaned:
        return ""
    if cleaned in geo_city_names:
        return cleaned
    for suf in ("市", "区", "县", "盟", "地区"):
        if f"{cleaned}{suf}" in geo_city_names:
            return f"{cleaned}{suf}"

    stem = _strip_city_suffix(cleaned)
    for gname in geo_city_names:
        if gname == cleaned or _strip_city_suffix(gname) == stem:
            return gname
    if len(stem) >= 2:
        for gname in geo_city_names:
            if gname.startswith(stem) or stem in gname:
                return gname
    return cleaned


@dataclass(slots=True)
class RegionStatSummary:
    """Aggregated birding statistics for a single province, prefecture/city, or national scope."""

    region_key: str
    display_name: str
    species_count: int
    photo_count: int
    spot_count: int
    visit_days: int
    checklist_count: int = 0
    reference_species_count: int = 0
    species_cards: list[FieldGuideSpeciesCard] = field(default_factory=list)


@dataclass(slots=True)
class RegionalBirdStats:
    """Complete 3-level (National -> Province -> Prefecture/City) regional birding statistics."""

    year_filter: int | None
    available_years: list[int]
    national: RegionStatSummary
    lit_province_count: int
    lit_city_count: int
    provinces: dict[str, RegionStatSummary]
    cities_by_province: dict[str, dict[str, RegionStatSummary]]
    source_mode: str = "all"

    def province_species_counts(self) -> dict[str, int]:
        return {k: v.species_count for k, v in self.provinces.items()}

    def city_species_counts(self, province_canon: str) -> dict[str, int]:
        city_map = self.cities_by_province.get(province_canon, {})
        return {k: v.species_count for k, v in city_map.items() if k != "__uncategorized__"}


def _build_species_cards_from_bucket(
    bucket: dict[str, dict[str, object]],
    taxonomy: TaxonomyMapper,
    global_covers: dict[str, tuple[int | None, str | None, str | None, tuple[float, float, float, float] | None]] | None = None,
) -> list[FieldGuideSpeciesCard]:
    cards_with_sort: list[tuple[tuple[int, int, str], FieldGuideSpeciesCard]] = []
    for sp_cn, info in bucket.items():
        taxon = taxonomy.lookup_by_cn(sp_cn)
        cover_pid = info["cover_photo_id"]
        cover_thumb = info["cover_thumbnail_path"]
        cover_file = info["cover_file_path"]
        cover_crop = info.get("cover_crop")
        if cover_pid is None and global_covers and sp_cn in global_covers:
            cover_pid, cover_thumb, cover_file, cover_crop = global_covers[sp_cn]
        photo_cnt = int(info["photo_count"])
        cl_cnt = int(info.get("checklist_count", 0))
        card = FieldGuideSpeciesCard(
            common_name_cn=sp_cn,
            scientific_name=str(info["scientific_name"] or (taxon.scientific_name if taxon else "")),
            common_name_en=str(info["common_name_en"] or (taxon.common_name_en if taxon else "")),
            order_cn=str(info["order_cn"] or (taxon.order_cn if taxon else "")),
            family_cn=str(info["family_cn"] or (taxon.family_cn if taxon else "")),
            is_lit=True,
            photo_count=photo_cnt,
            cover_photo_id=cover_pid,  # type: ignore[arg-type]
            cover_thumbnail_path=cover_thumb,  # type: ignore[arg-type]
            cover_file_path=cover_file,  # type: ignore[arg-type]
            cover_crop=cover_crop,  # type: ignore[arg-type]
            first_seen_date=info["first_seen_date"],  # type: ignore[arg-type]
        )
        cards_with_sort.append(((-photo_cnt, -cl_cnt, sp_cn), card))
    cards_with_sort.sort(key=lambda x: x[0])
    return [c for _, c in cards_with_sort]


class _RegionAccumulator:
    __slots__ = ("photo_ids", "checklist_ids", "spots", "days", "species_map")

    def __init__(self) -> None:
        self.photo_ids: set[int] = set()
        self.checklist_ids: set[int] = set()
        self.spots: set[str] = set()
        self.days: set[str] = set()
        self.species_map: dict[str, dict[str, object]] = {}

    def add_photo(
        self,
        *,
        photo_id: int,
        species_cn: str,
        scientific_name: str,
        common_name_en: str,
        order_cn: str,
        family_cn: str,
        thumbnail_path: str | None,
        file_path: str,
        cover_crop: tuple[float, float, float, float] | None = None,
        taken_date: str,
        location_name: str,
    ) -> None:
        self.photo_ids.add(photo_id)
        if location_name:
            self.spots.add(location_name)
        if taken_date:
            self.days.add(taken_date)

        entry = self.species_map.get(species_cn)
        if entry is None:
            self.species_map[species_cn] = {
                "scientific_name": scientific_name,
                "common_name_en": common_name_en,
                "order_cn": order_cn,
                "family_cn": family_cn,
                "photo_ids": {photo_id},
                "photo_count": 1,
                "checklist_ids": set(),
                "checklist_count": 0,
                "cover_photo_id": photo_id,
                "cover_thumbnail_path": thumbnail_path,
                "cover_file_path": file_path,
                "cover_crop": cover_crop,
                "first_seen_date": taken_date or None,
            }
        else:
            pid_set: set[int] = entry["photo_ids"]  # type: ignore[assignment]
            if photo_id not in pid_set:
                pid_set.add(photo_id)
                entry["photo_count"] = len(pid_set)
            if entry["cover_photo_id"] is None:
                entry["cover_photo_id"] = photo_id
                entry["cover_thumbnail_path"] = thumbnail_path
                entry["cover_file_path"] = file_path
                entry["cover_crop"] = cover_crop
            if taken_date and (not entry["first_seen_date"] or taken_date < str(entry["first_seen_date"])):
                entry["first_seen_date"] = taken_date

    def add_checklist_item(
        self,
        *,
        checklist_id: int,
        species_cn: str,
        scientific_name: str,
        obs_date: str,
        location_name: str,
    ) -> None:
        self.checklist_ids.add(checklist_id)
        if location_name:
            self.spots.add(location_name)
        if obs_date:
            self.days.add(obs_date)

        entry = self.species_map.get(species_cn)
        if entry is None:
            self.species_map[species_cn] = {
                "scientific_name": scientific_name,
                "common_name_en": "",
                "order_cn": "",
                "family_cn": "",
                "photo_ids": set(),
                "photo_count": 0,
                "checklist_ids": {checklist_id},
                "checklist_count": 1,
                "cover_photo_id": None,
                "cover_thumbnail_path": None,
                "cover_file_path": None,
                "first_seen_date": obs_date or None,
            }
        else:
            cid_set: set[int] = entry["checklist_ids"]  # type: ignore[assignment]
            if checklist_id not in cid_set:
                cid_set.add(checklist_id)
                entry["checklist_count"] = len(cid_set)
            if not entry["scientific_name"] and scientific_name:
                entry["scientific_name"] = scientific_name
            if obs_date and (not entry["first_seen_date"] or obs_date < str(entry["first_seen_date"])):
                entry["first_seen_date"] = obs_date

    def to_summary(
        self,
        region_key: str,
        display_name: str,
        taxonomy: TaxonomyMapper,
        *,
        reference_species_count: int = 0,
        global_covers: dict[str, tuple[int | None, str | None, str | None, tuple[float, float, float, float] | None]] | None = None,
    ) -> RegionStatSummary:
        return RegionStatSummary(
            region_key=region_key,
            display_name=display_name,
            species_count=len(self.species_map),
            photo_count=len(self.photo_ids),
            checklist_count=len(self.checklist_ids),
            spot_count=len(self.spots),
            visit_days=len(self.days),
            reference_species_count=reference_species_count,
            species_cards=_build_species_cards_from_bucket(
                self.species_map,
                taxonomy,
                global_covers=global_covers,
            ),
        )


def _resolve_admin_region(
    raw_prov: str,
    raw_city: str,
    loc_name: str,
    lat: float | None,
    lng: float | None,
    fav_admin: dict[str, tuple[str, str]],
    fav_coords: dict[str, tuple[float, float]],
) -> tuple[str, str]:
    """Resolve canonical short province name and city name from explicit fields, favorite spots, or GPS/text."""
    prov_canon = normalize_province_name(raw_prov) if raw_prov else ""
    city_name = (raw_city or "").strip()

    if (not prov_canon or not city_name) and loc_name and loc_name in fav_admin:
        fp, fc = fav_admin[loc_name]
        if not prov_canon and fp:
            prov_canon = fp
        if not city_name and fc:
            city_name = fc

    eff_lat, eff_lng = lat, lng
    if (eff_lat is None or eff_lng is None) and loc_name and loc_name in fav_coords:
        eff_lat, eff_lng = fav_coords[loc_name]

    if not prov_canon or not city_name:
        inf_p, inf_c = infer_province_city(
            lat=eff_lat,
            lng=eff_lng,
            subnational1_code=prov_canon,
            text_hint=loc_name,
        )
        if not prov_canon and inf_p:
            prov_canon = normalize_province_name(inf_p) or inf_p
        if not city_name and inf_c:
            city_name = inf_c

    return prov_canon, city_name


def build_regional_bird_stats(
    db: GalleryDatabase,
    taxonomy: TaxonomyMapper,
    *,
    year: int | None = None,
    source_mode: str = "all",
) -> RegionalBirdStats:
    """Aggregate archived bird photos and/or imported birding checklists into National -> Province -> City summaries.

    Args:
        source_mode: ``"all"`` (photos + checklists, default), ``"photos"``, or ``"checklists"``.
    """
    mode = source_mode if source_mode in ("all", "photos", "checklists") else "all"
    include_photos = mode in ("all", "photos")
    include_checklists = mode in ("all", "checklists")

    geo = load_china_admin_geo()
    prov_geo_map: dict[str, list[dict]] = geo.get("provinces") or {}  # type: ignore[assignment]
    geo_city_names_by_prov: dict[str, list[str]] = {
        p: [str(f.get("name") or "") for f in feats if f.get("name")]
        for p, feats in prov_geo_map.items()
    }

    with db.connect() as conn:
        photo_rows = conn.execute(
            """
            SELECT
                p.id AS photo_id,
                p.file_path AS file_path,
                p.thumbnail_path AS thumbnail_path,
                SUBSTR(COALESCE(NULLIF(TRIM(p.manual_date), ''), NULLIF(TRIM(p.taken_date), ''), ''), 1, 10) AS obs_date,
                TRIM(COALESCE(p.location_name, '')) AS location_name,
                TRIM(COALESCE(p.location_province, '')) AS location_province,
                TRIM(COALESCE(p.location_city, '')) AS location_city,
                p.gps_lat AS gps_lat,
                p.gps_lon AS gps_lon,
                TRIM(ps.common_name_cn) AS species_cn,
                ps.scientific_name AS scientific_name,
                ps.common_name_en AS common_name_en,
                ps.order_cn AS order_cn,
                ps.family_cn AS family_cn,
                CASE WHEN sc.photo_id = p.id THEN 1 ELSE 0 END AS is_custom_cover,
                CASE WHEN sc.photo_id = p.id THEN sc.crop_x ELSE NULL END AS cover_crop_x,
                CASE WHEN sc.photo_id = p.id THEN sc.crop_y ELSE NULL END AS cover_crop_y,
                CASE WHEN sc.photo_id = p.id THEN sc.crop_w ELSE NULL END AS cover_crop_w,
                CASE WHEN sc.photo_id = p.id THEN sc.crop_h ELSE NULL END AS cover_crop_h
            FROM photo_species ps
            JOIN photos p ON p.id = ps.photo_id
            LEFT JOIN species_covers sc ON sc.species_cn = ps.common_name_cn
            WHERE p.is_rejected = 0 AND TRIM(ps.common_name_cn) != ''
            ORDER BY is_custom_cover DESC, p.rating DESC, p.pick_flag DESC, p.is_raw ASC, p.best_sharpness DESC, p.id ASC
            """
        ).fetchall()

        checklist_rows = conn.execute(
            """
            SELECT
                c.id AS checklist_id,
                SUBSTR(TRIM(COALESCE(c.obs_date, '')), 1, 10) AS obs_date,
                TRIM(COALESCE(c.location_name, '')) AS location_name,
                TRIM(COALESCE(c.province, '')) AS province,
                TRIM(COALESCE(c.city, '')) AS city,
                c.lat AS lat,
                c.lng AS lng,
                TRIM(ci.common_name_cn) AS species_cn,
                TRIM(COALESCE(ci.scientific_name, '')) AS scientific_name
            FROM birding_checklist_items ci
            JOIN birding_checklists c ON c.id = ci.checklist_id
            WHERE TRIM(ci.common_name_cn) != ''
            ORDER BY c.obs_date ASC, c.id ASC
            """
        ).fetchall()

        fav_rows = conn.execute(
            "SELECT name, province, city, lat, lng FROM favorite_locations"
        ).fetchall()

    fav_admin: dict[str, tuple[str, str]] = {}
    fav_coords: dict[str, tuple[float, float]] = {}
    for fr in fav_rows:
        nm = str(fr["name"] or "").strip()
        if not nm:
            continue
        fp = normalize_province_name(str(fr["province"] or ""))
        fc = str(fr["city"] or "").strip()
        if fp or fc:
            fav_admin[nm] = (fp, fc)
        if fr["lat"] is not None and fr["lng"] is not None:
            fav_coords[nm] = (float(fr["lat"]), float(fr["lng"]))

    # Best global cover photo per species (already ordered by custom cover -> rating -> sharpness)
    def _extract_row_crop(row) -> tuple[float, float, float, float] | None:
        if (
            row["cover_crop_x"] is not None
            and row["cover_crop_y"] is not None
            and row["cover_crop_w"] is not None
            and row["cover_crop_h"] is not None
        ):
            return GalleryDatabase._normalize_cover_crop(
                (
                    float(row["cover_crop_x"]),
                    float(row["cover_crop_y"]),
                    float(row["cover_crop_w"]),
                    float(row["cover_crop_h"]),
                )
            )
        return None

    global_covers: dict[str, tuple[int | None, str | None, str | None, tuple[float, float, float, float] | None]] = {}
    # Seed alias-resolved custom covers first so Zheng 4th <-> AviList switches preserve pinned covers & crops
    for raw_cov_cn, cov_pid, cov_thumb, cov_fp, cov_crop in db.list_species_cover_records():
        ctax = taxonomy.lookup_by_cn(raw_cov_cn)
        canon_sp = ctax.common_name_cn if ctax is not None and ctax.common_name_cn else raw_cov_cn
        if canon_sp not in global_covers or raw_cov_cn == canon_sp:
            global_covers[canon_sp] = (cov_pid, cov_thumb, cov_fp or "", cov_crop)

    for r in photo_rows:
        raw_sp = str(r["species_cn"])
        raw_sci = str(r["scientific_name"] or "")
        taxon = taxonomy.lookup_by_cn(raw_sp) or (taxonomy.lookup(raw_sci) if raw_sci else None)
        sp = taxon.common_name_cn if taxon is not None and taxon.common_name_cn else raw_sp
        if sp not in global_covers:
            global_covers[sp] = (
                int(r["photo_id"]),
                r["thumbnail_path"],
                str(r["file_path"] or ""),
                _extract_row_crop(r),
            )

    years_set: set[int] = set()
    nat_acc = _RegionAccumulator()
    prov_accs: dict[str, _RegionAccumulator] = {}
    city_accs: dict[str, dict[str, _RegionAccumulator]] = {}

    if include_photos:
        for r in photo_rows:
            obs_date = str(r["obs_date"] or "")
            row_year: int | None = None
            if len(obs_date) >= 4 and obs_date[:4].isdigit():
                row_year = int(obs_date[:4])
                years_set.add(row_year)

            if year is not None and row_year != year:
                continue

            photo_id = int(r["photo_id"])
            raw_sp = str(r["species_cn"])
            raw_sci = str(r["scientific_name"] or "")
            taxon = taxonomy.lookup_by_cn(raw_sp) or (taxonomy.lookup(raw_sci) if raw_sci else None)
            sp_cn = taxon.common_name_cn if taxon is not None and taxon.common_name_cn else raw_sp
            loc_name = str(r["location_name"] or "")
            prov_canon, city_name = _resolve_admin_region(
                str(r["location_province"] or ""),
                str(r["location_city"] or ""),
                loc_name,
                r["gps_lat"],
                r["gps_lon"],
                fav_admin,
                fav_coords,
            )

            add_kwargs = dict(
                photo_id=photo_id,
                species_cn=sp_cn,
                scientific_name=(taxon.scientific_name if taxon else "") or raw_sci,
                common_name_en=(taxon.common_name_en if taxon else "") or str(r["common_name_en"] or ""),
                order_cn=(taxon.order_cn if taxon else "") or str(r["order_cn"] or ""),
                family_cn=(taxon.family_cn if taxon else "") or str(r["family_cn"] or ""),
                thumbnail_path=r["thumbnail_path"],
                file_path=str(r["file_path"] or ""),
                cover_crop=_extract_row_crop(r),
                taken_date=obs_date,
                location_name=loc_name,
            )
            nat_acc.add_photo(**add_kwargs)

            if prov_canon:
                p_acc = prov_accs.get(prov_canon)
                if p_acc is None:
                    p_acc = _RegionAccumulator()
                    prov_accs[prov_canon] = p_acc
                p_acc.add_photo(**add_kwargs)

                geo_names = geo_city_names_by_prov.get(prov_canon, [])
                city_key = match_city_to_geo_name(city_name, geo_names) if city_name else "__uncategorized__"

                c_map = city_accs.setdefault(prov_canon, {})
                c_acc = c_map.get(city_key)
                if c_acc is None:
                    c_acc = _RegionAccumulator()
                    c_map[city_key] = c_acc
                c_acc.add_photo(**add_kwargs)

    if include_checklists:
        for r in checklist_rows:
            obs_date = str(r["obs_date"] or "")
            row_year = None
            if len(obs_date) >= 4 and obs_date[:4].isdigit():
                row_year = int(obs_date[:4])
                years_set.add(row_year)

            if year is not None and row_year != year:
                continue

            cid = int(r["checklist_id"])
            raw_sp = str(r["species_cn"])
            taxon = taxonomy.lookup_by_cn(raw_sp)
            sp_cn = taxon.common_name_cn if taxon else raw_sp
            sci = str(r["scientific_name"] or "") or (taxon.scientific_name if taxon else "")
            loc_name = str(r["location_name"] or "")
            prov_canon, city_name = _resolve_admin_region(
                str(r["province"] or ""),
                str(r["city"] or ""),
                loc_name,
                r["lat"],
                r["lng"],
                fav_admin,
                fav_coords,
            )

            cl_kwargs = dict(
                checklist_id=cid,
                species_cn=sp_cn,
                scientific_name=sci,
                obs_date=obs_date,
                location_name=loc_name,
            )
            nat_acc.add_checklist_item(**cl_kwargs)

            if prov_canon:
                p_acc = prov_accs.get(prov_canon)
                if p_acc is None:
                    p_acc = _RegionAccumulator()
                    prov_accs[prov_canon] = p_acc
                p_acc.add_checklist_item(**cl_kwargs)

                geo_names = geo_city_names_by_prov.get(prov_canon, [])
                city_key = match_city_to_geo_name(city_name, geo_names) if city_name else "__uncategorized__"

                c_map = city_accs.setdefault(prov_canon, {})
                c_acc = c_map.get(city_key)
                if c_acc is None:
                    c_acc = _RegionAccumulator()
                    c_map[city_key] = c_acc
                c_acc.add_checklist_item(**cl_kwargs)

    provinces_out: dict[str, RegionStatSummary] = {}
    for p_canon, acc in prov_accs.items():
        provinces_out[p_canon] = acc.to_summary(
            p_canon,
            format_province_display_name(p_canon),
            taxonomy,
            reference_species_count=get_province_species_count(p_canon),
            global_covers=global_covers,
        )

    cities_out: dict[str, dict[str, RegionStatSummary]] = {}
    lit_cities_total = 0
    for p_canon, c_map in city_accs.items():
        inner: dict[str, RegionStatSummary] = {}
        for c_key, acc in c_map.items():
            disp = "未分地市" if c_key == "__uncategorized__" else c_key
            inner[c_key] = acc.to_summary(
                c_key,
                disp,
                taxonomy,
                global_covers=global_covers,
            )
            if c_key != "__uncategorized__":
                lit_cities_total += 1
        cities_out[p_canon] = inner

    nat_summary = nat_acc.to_summary(
        "china",
        "全国",
        taxonomy,
        reference_species_count=taxonomy.china_species_count,
        global_covers=global_covers,
    )

    return RegionalBirdStats(
        year_filter=year,
        available_years=sorted(years_set, reverse=True),
        national=nat_summary,
        lit_province_count=len(provinces_out),
        lit_city_count=lit_cities_total,
        provinces=provinces_out,
        cities_by_province=cities_out,
        source_mode=mode,
    )
