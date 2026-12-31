"""Unified birding record exporter supporting both China BirdReport (Zheng 4th Ed. `.xls`)
and eBird (AviList official 19-column Record Format Extended `.csv`) with automatic taxonomy translation.
"""

from __future__ import annotations

import csv
import gzip
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

import xlwt

from bird_gallery.china_regions import PROVINCE_TO_EBIRD_CODE, normalize_province_name
from bird_gallery.taxonomy import BIRDREPORT_SYNONYM_TO_SCI, TaxonomyMapper

PLATFORM_BIRDREPORT = "birdreport"  # 中国观鸟记录中心（郑四版名录 .xls）
PLATFORM_EBIRD = "ebird"            # eBird（AviList 名录 .csv）

_ILLEGAL_FILENAME_RE = re.compile(r'[\\/:*?"<>|\r\n\t]+')
_PLATFORM_TAXONOMY_CACHE: dict[str, dict[str, str]] | None = None
_PLATFORM_CN_SPLITS_CACHE: dict[str, str] | None = None
_DEFAULT_TAXONOMY_CACHE: TaxonomyMapper | None = None

# Fallback China split redirects in case an older bundle without `cn_splits` is loaded
_DEFAULT_CN_SPLITS: dict[str, str] = {
    "赤红山椒鸟": "pericrocotus speciosus",
    "紫水鸡": "porphyrio poliocephalus",
    "白燕鸥": "gygis candida",
    "白额燕尾": "enicurus sinensis",
    "绿鹭": "butorides atricapilla",
    "北美绿鹭": "butorides virescens",
}


def _resolve_platform_taxonomy_path() -> Path | None:
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        cand = Path(meipass) / "data" / "platform_taxonomy_map.json.gz"
        if cand.is_file():
            return cand
    repo_cand = Path(__file__).resolve().parents[2] / "data" / "platform_taxonomy_map.json.gz"
    if repo_cand.is_file():
        return repo_cand
    return None


def load_platform_taxonomy_map() -> dict[str, dict[str, str]]:
    """Load bundled offline AviList/eBird <-> Zheng 4th species mapping keyed by lowercase scientific name."""
    global _PLATFORM_TAXONOMY_CACHE, _PLATFORM_CN_SPLITS_CACHE
    if _PLATFORM_TAXONOMY_CACHE is not None:
        return _PLATFORM_TAXONOMY_CACHE
    out: dict[str, dict[str, str]] = {}
    splits: dict[str, str] = dict(_DEFAULT_CN_SPLITS)
    path = _resolve_platform_taxonomy_path()
    if path is not None:
        try:
            with gzip.open(path, "rb") as gz:
                raw = json.loads(gz.read().decode("utf-8"))
            species_dict = raw.get("species") if isinstance(raw, dict) else None
            if isinstance(species_dict, dict):
                out = {str(k).lower(): v for k, v in species_dict.items() if isinstance(v, dict)}
            cn_splits = raw.get("cn_splits") if isinstance(raw, dict) else None
            if isinstance(cn_splits, dict):
                for cn_k, sci_v in cn_splits.items():
                    if cn_k and sci_v:
                        splits[str(cn_k).strip()] = str(sci_v).strip().lower()
        except (OSError, ValueError, TypeError):
            pass
    _PLATFORM_TAXONOMY_CACHE = out
    _PLATFORM_CN_SPLITS_CACHE = splits
    return out


def _load_platform_cn_splits() -> dict[str, str]:
    if _PLATFORM_CN_SPLITS_CACHE is None:
        load_platform_taxonomy_map()
    return _PLATFORM_CN_SPLITS_CACHE or dict(_DEFAULT_CN_SPLITS)


@dataclass(frozen=True, slots=True)
class ResolvedPlatformSpecies:
    """Taxonomic resolution for exporting a species to BirdReport (Zheng 4th) or eBird (AviList)."""

    source_cn: str
    scientific_name: str
    birdreport_cn: str       # Zheng 4th Ed. Chinese name for birdreport.cn
    avilist_cn: str          # AviList / eBird Simplified Chinese name (CSV col 1)
    avilist_en: str          # AviList / eBird official English Common Name
    avilist_genus: str       # AviList Genus (CSV col 2)
    avilist_species: str     # AviList Species epithet (CSV col 3)
    differs_between_platforms: bool
    birdreport_renamed_from_source: bool
    ebird_cn_differs_from_source: bool

    def display_for_platform(self, platform: str) -> str:
        if platform == PLATFORM_EBIRD:
            if self.avilist_cn and self.avilist_en:
                return f"{self.avilist_cn} · {self.avilist_en}"
            return self.avilist_en or self.avilist_cn or self.source_cn
        return self.birdreport_cn or self.source_cn

    def rename_note_for_platform(self, platform: str) -> str:
        if platform == PLATFORM_EBIRD:
            if self.avilist_cn and self.avilist_cn != self.source_cn:
                return f"图库原名「{self.source_cn}」→ AviList「{self.avilist_cn}」({self.avilist_en})"
            if self.differs_between_platforms and self.birdreport_cn != self.avilist_cn:
                return f"郑四「{self.birdreport_cn}」→ AviList「{self.avilist_cn}」({self.avilist_en})"
            return ""
        if self.birdreport_renamed_from_source:
            return f"图库原名「{self.source_cn}」→ 郑四版「{self.birdreport_cn}」"
        return ""


def _get_fallback_taxonomy() -> TaxonomyMapper:
    global _DEFAULT_TAXONOMY_CACHE
    if _DEFAULT_TAXONOMY_CACHE is None:
        _DEFAULT_TAXONOMY_CACHE = TaxonomyMapper()
    return _DEFAULT_TAXONOMY_CACHE


def resolve_species_for_platform(
    species_cn: str,
    taxonomy: TaxonomyMapper | None = None,
    *,
    scientific_hint: str = "",
) -> ResolvedPlatformSpecies:
    """Resolve a bird species across BirdGalleryStudio, BirdReport (Zheng 4th), and eBird (AviList)."""
    src = (species_cn or "").strip()
    pmap = load_platform_taxonomy_map()
    cn_splits = _load_platform_cn_splits()
    tax = taxonomy if taxonomy is not None else _get_fallback_taxonomy()

    taxon = None
    if scientific_hint:
        taxon = tax.lookup(scientific_hint)
    if taxon is None and src:
        taxon = tax.lookup_by_cn(src)
    if taxon is None and src in BIRDREPORT_SYNONYM_TO_SCI:
        taxon = tax.lookup(BIRDREPORT_SYNONYM_TO_SCI[src])

    # Prefer exact pmap hit from unambiguous taxon/scientific_hint before applying fallback cn_splits,
    # so Zheng 4th species like 海南画眉 (Garrulax owstoni -> z='海南画眉', a='画眉') keep distinct BirdReport names!
    taxon_sci = (taxon.scientific_name.strip() if taxon and taxon.scientific_name else "") or scientific_hint.strip()
    taxon_key = TaxonomyMapper.normalize_scientific(taxon_sci) if taxon_sci else ""
    split_sci = cn_splits.get(src, "")

    if taxon_key and taxon_key in pmap:
        sci_raw = taxon_sci
        entry = pmap[taxon_key]
    elif split_sci and split_sci in pmap:
        sci_raw = split_sci
        entry = pmap[split_sci]
    elif taxon_sci:
        sci_raw = taxon_sci
        entry = pmap.get(taxon_key, {})
    elif split_sci:
        sci_raw = split_sci
        entry = {}
    elif src in BIRDREPORT_SYNONYM_TO_SCI:
        sci_raw = BIRDREPORT_SYNONYM_TO_SCI[src]
        entry = pmap.get(TaxonomyMapper.normalize_scientific(sci_raw), {})
    else:
        sci_raw = ""
        entry = {}

    avilist_sci = str(entry.get("s") or sci_raw or "").strip()
    parts = avilist_sci.split()
    genus = parts[0] if len(parts) >= 1 else ""
    epithet = parts[1] if len(parts) >= 2 else ""

    avilist_en = str(entry.get("e") or (taxon.common_name_en if taxon else "") or "").strip()
    avilist_cn = str(entry.get("a") or (taxon.common_name_cn if taxon else "") or src).strip()
    birdreport_cn = str(entry.get("z") or (taxon.common_name_cn if taxon else "") or src).strip()

    differs = bool(avilist_cn and birdreport_cn and avilist_cn != birdreport_cn)
    br_renamed = bool(birdreport_cn and src and birdreport_cn != src)
    eb_renamed = bool(avilist_cn and src and avilist_cn != src)

    return ResolvedPlatformSpecies(
        source_cn=src,
        scientific_name=avilist_sci,
        birdreport_cn=birdreport_cn,
        avilist_cn=avilist_cn,
        avilist_en=avilist_en,
        avilist_genus=genus,
        avilist_species=epithet,
        differs_between_platforms=differs,
        birdreport_renamed_from_source=br_renamed,
        ebird_cn_differs_from_source=eb_renamed,
    )


def sanitize_export_segment(text: str, *, fallback: str) -> str:
    """Clean a date or birding location string so it is safe inside a Windows/macOS/Linux filename."""
    cleaned = _ILLEGAL_FILENAME_RE.sub("_", (text or "").strip())
    cleaned = cleaned.strip(" .")
    return cleaned or fallback


def build_birding_export_filename(
    date_str: str,
    location_name: str,
    *,
    platform: str = PLATFORM_BIRDREPORT,
) -> str:
    """Build target filename: `{日期}-{观鸟点}.xls` (BirdReport) or `{日期}-{观鸟点}-eBird.csv` (eBird)."""
    d_part = sanitize_export_segment(date_str, fallback="未知日期")
    loc_part = sanitize_export_segment(location_name, fallback="未填写观鸟点")
    if platform == PLATFORM_EBIRD:
        return f"{d_part}-{loc_part}-eBird.csv"
    return f"{d_part}-{loc_part}.xls"


def _format_ebird_date_mdy(date_str: str) -> str:
    """Convert YYYY-MM-DD into strict eBird `MM/DD/YYYY` date format."""
    s = (date_str or "").strip()[:10]
    m = re.match(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})$", s)
    if m:
        return f"{int(m.group(2)):02d}/{int(m.group(3)):02d}/{int(m.group(1)):04d}"
    return s


def _resolve_ebird_country_and_state(province: str) -> tuple[str, str]:
    """Map Chinese province name to eBird `(country_code, state_province_code)` pair."""
    canon = normalize_province_name(province) if province else ""
    eb_code = PROVINCE_TO_EBIRD_CODE.get(canon, "")
    if eb_code in ("HK", "MO", "TW"):
        return (eb_code, "")
    if eb_code.startswith("CN-"):
        return ("CN", eb_code.split("-", 1)[1])
    return ("CN", "")


def _clean_csv_text(val: str) -> str:
    """Strip quotes and newlines as recommended by eBird CSV import guidelines."""
    return (val or "").replace('"', "'").replace("\r", " ").replace("\n", " ").strip()


def export_birding_records_xls(
    output_path: Path | str,
    records: Sequence[tuple[str, int] | tuple[str, int, str]],
    *,
    taxonomy: TaxonomyMapper | None = None,
) -> Path:
    """Write `(species_cn, count[, scientific_hint])` rows to standard BIFF8 `.xls` (`Sheet1`: `中文名`, `数量`)."""
    dest = Path(output_path)
    if dest.suffix.lower() != ".xls":
        dest = dest.with_suffix(".xls")
    dest.parent.mkdir(parents=True, exist_ok=True)

    wb = xlwt.Workbook(encoding="utf-8")
    ws = wb.add_sheet("Sheet1")

    header_style = xlwt.XFStyle()
    header_font = xlwt.Font()
    header_font.bold = True
    header_style.font = header_font

    ws.write(0, 0, "中文名", header_style)
    ws.write(0, 1, "数量", header_style)

    # Merge any synonym / split rows that map to the same Zheng 4th BirdReport species name
    merged_rows: dict[str, int] = {}
    for rec in records:
        sp_raw = str(rec[0] or "").strip()
        if not sp_raw:
            continue
        sci_hint = str(rec[2] or "").strip() if len(rec) >= 3 else ""
        resolved = resolve_species_for_platform(sp_raw, taxonomy, scientific_hint=sci_hint)
        target_cn = resolved.birdreport_cn or sp_raw
        try:
            qty = max(1, int(rec[1]))
        except (TypeError, ValueError):
            qty = 1
        merged_rows[target_cn] = merged_rows.get(target_cn, 0) + qty

    row_idx = 1
    for target_cn, qty in merged_rows.items():
        ws.write(row_idx, 0, target_cn)
        ws.write(row_idx, 1, qty)
        row_idx += 1

    ws.col(0).width = 256 * 24
    ws.col(1).width = 256 * 12

    wb.save(str(dest))
    return dest


def export_birding_records_ebird_csv(
    output_path: Path | str,
    records: Sequence[tuple[str, int] | tuple[str, int, str]],
    *,
    taxonomy: TaxonomyMapper | None = None,
    date_str: str = "",
    location_name: str = "",
    province: str = "",
    lat: float | None = None,
    lng: float | None = None,
    start_time: str = "",
    protocol: str = "Incidental",
    duration_minutes: int | None = None,
    all_reported: bool = False,
    observers: int = 1,
    submission_comments: str = "Exported from BirdGalleryStudio",
) -> Path:
    """Write official headerless 19-column eBird Record Format (Extended) `.csv` using AviList taxonomy."""
    dest = Path(output_path)
    if dest.suffix.lower() != ".csv":
        dest = dest.with_suffix(".csv")
    dest.parent.mkdir(parents=True, exist_ok=True)

    country_code, state_code = _resolve_ebird_country_and_state(province)
    eb_date = _format_ebird_date_mdy(date_str)
    loc_clean = _clean_csv_text(location_name) or "Unknown Birding Site"
    lat_str = f"{lat:.6f}" if lat is not None else ""
    lng_str = f"{lng:.6f}" if lng is not None else ""
    proto = protocol if protocol in ("Incidental", "Stationary", "Traveling", "Historical") else "Incidental"
    time_str = _clean_csv_text(start_time) or ("08:00" if proto in ("Stationary", "Traveling") else "")
    dur_str = str(max(1, int(duration_minutes))) if (duration_minutes and proto in ("Stationary", "Traveling")) else ""
    all_obs_flag = "Y" if all_reported else "N"
    obs_str = str(max(1, int(observers)))
    sub_note = _clean_csv_text(submission_comments)

    # Merge any synonym / lumped rows that resolve to the same AviList species
    merged_ebird: dict[tuple[str, str], tuple[str, str, str, int]] = {}
    for rec in records:
        sp_raw = str(rec[0] or "").strip()
        if not sp_raw:
            continue
        sci_hint = str(rec[2] or "").strip() if len(rec) >= 3 else ""
        resolved = resolve_species_for_platform(sp_raw, taxonomy, scientific_hint=sci_hint)
        try:
            qty = max(1, int(rec[1]))
        except (TypeError, ValueError):
            qty = 1
        cn_col = _clean_csv_text(resolved.avilist_cn or sp_raw or resolved.avilist_en)
        gen_col = _clean_csv_text(resolved.avilist_genus)
        sp_col = _clean_csv_text(resolved.avilist_species)
        dedup_key = (gen_col.lower(), sp_col.lower()) if (gen_col and sp_col) else (cn_col.lower(), "")
        if dedup_key in merged_ebird:
            prev_cn, prev_g, prev_s, prev_q = merged_ebird[dedup_key]
            merged_ebird[dedup_key] = (prev_cn, prev_g, prev_s, prev_q + qty)
        else:
            merged_ebird[dedup_key] = (cn_col, gen_col, sp_col, qty)

    # eBird Record Format (Extended): strict 19 positional columns, UTF-8, NO header row
    with open(dest, "w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, delimiter=",", quoting=csv.QUOTE_MINIMAL)
        for cn_col, gen_col, sp_col, qty in merged_ebird.values():
            writer.writerow(
                [
                    cn_col,                                                                 # 1. Common Name (AviList 中文名)
                    gen_col,                                                                # 2. Genus (AviList)
                    sp_col,                                                                 # 3. Species (AviList)
                    str(qty),                                                               # 4. Number
                    "",                                                                     # 5. Species Comments
                    loc_clean,                                                              # 6. Location Name
                    lat_str,                                                                # 7. Latitude
                    lng_str,                                                                # 8. Longitude
                    eb_date,                                                                # 9. Date (MM/DD/YYYY)
                    time_str,                                                               # 10. Start Time
                    state_code,                                                             # 11. State/Province
                    country_code,                                                           # 12. Country Code
                    proto,                                                                  # 13. Protocol
                    obs_str,                                                                # 14. Number of Observers
                    dur_str,                                                                # 15. Duration (minutes)
                    all_obs_flag,                                                           # 16. All Observations Reported
                    "",                                                                     # 17. Effort Distance Miles
                    "",                                                                     # 18. Effort Area Acres
                    sub_note,                                                               # 19. Submission Comments
                ]
            )
    return dest
