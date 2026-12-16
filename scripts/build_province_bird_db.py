"""Build compact offline `data/china_province_birds.json` from GBIF Aves occurrence facets (all 34 provinces)."""

from __future__ import annotations

import json
import sys
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from bird_gallery.taxonomy import TaxonomyMapper  # noqa: E402

# Province short name -> list of (country_code, stateProvince_or_None) queries on GBIF
PROVINCE_GBIF_QUERIES: dict[str, list[tuple[str, str | None]]] = {
    "北京": [("CN", "Beijing")],
    "上海": [("CN", "Shanghai")],
    "天津": [("CN", "Tianjin")],
    "重庆": [("CN", "Chongqing")],
    "河北": [("CN", "Hebei")],
    "山西": [("CN", "Shanxi")],
    "内蒙古": [("CN", "Nei Mongol"), ("CN", "Inner Mongolia")],
    "辽宁": [("CN", "Liaoning")],
    "吉林": [("CN", "Jilin")],
    "黑龙江": [("CN", "Heilongjiang")],
    "江苏": [("CN", "Jiangsu")],
    "浙江": [("CN", "Zhejiang")],
    "安徽": [("CN", "Anhui")],
    "福建": [("CN", "Fujian")],
    "江西": [("CN", "Jiangxi")],
    "山东": [("CN", "Shandong")],
    "河南": [("CN", "Henan")],
    "湖北": [("CN", "Hubei")],
    "湖南": [("CN", "Hunan")],
    "广东": [("CN", "Guangdong")],
    "广西": [("CN", "Guangxi")],
    "海南": [("CN", "Hainan")],
    "四川": [("CN", "Sichuan")],
    "贵州": [("CN", "Guizhou")],
    "云南": [("CN", "Yunnan")],
    "西藏": [("CN", "Xizang"), ("CN", "Tibet")],
    "陕西": [("CN", "Shaanxi")],
    "甘肃": [("CN", "Gansu")],
    "青海": [("CN", "Qinghai")],
    "宁夏": [("CN", "Ningxia"), ("CN", "Ningxia Hui")],
    "新疆": [("CN", "Xinjiang"), ("CN", "Xinjiang Uygur")],
    "香港": [("HK", None)],
    "澳门": [("MO", None)],
    "台湾": [("TW", None)],
}


def _fetch_gbif_binomials(country: str, state_province: str | None) -> set[str]:
    params = {
        "country": country,
        "classKey": "212",
        "limit": "0",
        "facet": "verbatimScientificName",
        "facetLimit": "2500",
    }
    if state_province:
        params["stateProvince"] = state_province
    url = "https://api.gbif.org/v1/occurrence/search?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": "BirdGalleryStudio/1.2"})
    with urllib.request.urlopen(req, timeout=25) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    out: set[str] = set()
    for facet in data.get("facets", []):
        for item in facet.get("counts", []):
            raw = str(item.get("name") or "").strip().lower()
            parts = raw.split()
            if len(parts) >= 2:
                out.add(f"{parts[0]} {parts[1]}")
    return out


def _fetch_province(prov: str, queries: list[tuple[str, str | None]]) -> tuple[str, set[str]]:
    binomials: set[str] = set()
    for country, sp in queries:
        try:
            binomials.update(_fetch_gbif_binomials(country, sp))
        except Exception as exc:
            print(f"[warn] {prov} ({country}/{sp}) failed: {exc}", file=sys.stderr)
    return prov, binomials


def main() -> None:
    taxonomy = TaxonomyMapper()
    sci_to_cn: dict[str, str] = {}
    for entry in taxonomy.all_entries(china_only=False):
        sci = " ".join(entry.scientific_name.strip().lower().split()[:2])
        if sci and entry.common_name_cn:
            if sci not in sci_to_cn or entry.in_china:
                sci_to_cn[sci] = entry.common_name_cn

    provinces_data: dict[str, list[str]] = {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        futs = {pool.submit(_fetch_province, prov, qs): prov for prov, qs in PROVINCE_GBIF_QUERIES.items()}
        for fut in as_completed(futs):
            prov, binomials = fut.result()
            matched_cn = sorted({sci_to_cn[b] for b in binomials if b in sci_to_cn})
            provinces_data[prov] = matched_cn
            print(f"  {prov}: {len(matched_cn)} species (from {len(binomials)} GBIF binomials)")

    ordered = {prov: provinces_data.get(prov, []) for prov in PROVINCE_GBIF_QUERIES}
    payload = {
        "source": "GBIF Aves Occurrence Facets (open biodiversity records mapped to BirdGalleryStudio taxonomy)",
        "province_count": len(ordered),
        "provinces": ordered,
    }
    out_path = ROOT / "data" / "china_province_birds.json"
    out_path.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"WROTE {out_path} ({out_path.stat().st_size / 1024:.1f} KB)")


if __name__ == "__main__":
    main()
