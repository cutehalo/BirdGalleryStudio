"""Rebuild data/taxonomy_cn.csv, data/taxonomy_cn.cache.bin, and enrich data/platform_taxonomy_map.json.gz
using 《中国鸟类分类与分布名录（第四版）》 (Zheng 4th Edition: 26 orders, 115 families, China BirdReport Z4)
while preserving ~9,500+ global non-China species and full Zheng4 <-> AviList bidirectional lookup/export.
"""

from __future__ import annotations

import csv
import gzip
import json
import sys
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from bird_gallery.taxonomy import TaxonomyMapper, compute_pinyin_fields  # noqa: E402

Z4_TAXON_URL = "https://raw.githubusercontent.com/CKRainbow/commonBird/main/database/birdreport_taxon_infos.json"
CH4_TO_EB_URL = "https://raw.githubusercontent.com/CKRainbow/commonBird/main/database/ch4_to_eb_taxon_map.json"

TAXONOMY_CSV = REPO_ROOT / "data" / "taxonomy_cn.csv"
PLATFORM_MAP_GZ = REPO_ROOT / "data" / "platform_taxonomy_map.json.gz"

# Zheng 4th Chinese Order -> Latin Order name (26 orders)
Z4_ORDER_CN_TO_LATIN: dict[str, str] = {
    "鸡形目": "Galliformes",
    "雁形目": "Anseriformes",
    "䴙䴘目": "Podicipediformes",
    "红鹳目": "Phoenicopteriformes",
    "鹲形目": "Phaethontiformes",
    "沙鸡目": "Pterocliformes",
    "鸽形目": "Columbiformes",
    "夜鹰目": "Caprimulgiformes",
    "鹃形目": "Cuculiformes",
    "鸨形目": "Otidiformes",
    "鹤形目": "Gruiformes",
    "潜鸟目": "Gaviiformes",
    "鹱形目": "Procellariiformes",
    "鹳形目": "Ciconiiformes",
    "鹈形目": "Pelecaniformes",
    "鲣鸟目": "Suliformes",
    "鸻形目": "Charadriiformes",
    "鸮形目": "Strigiformes",
    "鹰形目": "Accipitriformes",
    "咬鹃目": "Trogoniformes",
    "犀鸟目": "Bucerotiformes",
    "佛法僧目": "Coraciiformes",
    "啄木鸟目": "Piciformes",
    "隼形目": "Falconiformes",
    "鹦鹉目": "Psittaciformes",
    "雀形目": "Passeriformes",
}


def _fetch_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "BirdGalleryStudio/1.3"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _norm_sci(raw: str) -> str:
    return " ".join((raw or "").strip().split())


def main() -> None:
    print("[1/5] Loading existing taxonomy_cn.csv & platform_taxonomy_map.json.gz...")
    with TAXONOMY_CSV.open("r", encoding="utf-8-sig", newline="") as fh:
        old_rows = list(csv.DictReader(fh))
    old_by_sci = {_norm_sci(r["scientific_name"]).lower(): r for r in old_rows if r.get("scientific_name")}
    old_fam_cn_to_latin: dict[str, str] = {}
    for r in old_rows:
        fcn = (r.get("family_cn") or "").strip()
        fn = (r.get("family_name") or "").strip()
        if fcn and fn and fcn not in old_fam_cn_to_latin:
            old_fam_cn_to_latin[fcn] = fn

    with gzip.open(PLATFORM_MAP_GZ, "rb") as gz:
        pmap_payload = json.loads(gz.read().decode("utf-8"))
    pmap_species: dict[str, dict[str, str]] = pmap_payload.get("species", {})
    cn_splits: dict[str, str] = pmap_payload.get("cn_splits", {})

    print("[2/5] Fetching MIT-licensed Zheng 4th (Z4) checklist & CH4->eBird Latin map...")
    raw_br = _fetch_json(Z4_TAXON_URL)
    ch4_to_eb_raw: dict[str, str] = _fetch_json(CH4_TO_EB_URL)
    ch4_to_eb: dict[str, str] = {}
    for k, v in ch4_to_eb_raw.items():
        if not k or not v:
            continue
        target = v[0] if isinstance(v, list) else v
        if isinstance(target, str) and target.strip():
            ch4_to_eb[_norm_sci(k).lower()] = _norm_sci(target).lower()

    # Official Zheng 4th edition sequence: IDs 4001..5510 (26 orders, 115 families)
    z4_items = sorted(
        [v for v in raw_br["Z4"].values() if 4001 <= int(v["id"]) <= 5510],
        key=lambda x: int(x["id"]),
    )
    print(
        f"  -> Loaded {len(z4_items)} Zheng 4th species | "
        f"{len({x['taxonordername'].strip() for x in z4_items})} orders | "
        f"{len({x['taxonfamilyname'].strip() for x in z4_items})} families"
    )

    print("[3/5] Building merged taxonomy_cn.csv (Zheng 4th China first + Global non-China)...")
    z4_rows: list[dict[str, str]] = []
    z4_sci_keys: set[str] = set()
    z4_cn_set: set[str] = set()
    z4_eb_sci_targets: set[str] = set()
    # Alias map: legacy/AviList sci or cn -> Zheng 4th canonical lowercase scientific_name
    z4_alias_sci: dict[str, str] = {}
    z4_alias_cn: dict[str, str] = {}

    # Precompute all Zheng 4th scientific names so a split species never clobbers another Zheng 4th species's `z`
    all_z4_scis = {_norm_sci(it["latinname"]).lower() for it in z4_items}

    for item in z4_items:
        sci = _norm_sci(item["latinname"])
        sci_low = sci.lower()
        cn = item["name"].strip()
        en = item["englishname"].strip()
        ord_cn = item["taxonordername"].strip()
        fam_cn = item["taxonfamilyname"].strip()

        eb_sci_low = cn_splits.get(cn) or ch4_to_eb.get(sci_low) or sci_low
        old_rec = old_by_sci.get(sci_low) or old_by_sci.get(eb_sci_low)

        ord_name = Z4_ORDER_CN_TO_LATIN.get(ord_cn) or (old_rec.get("order_name", "") if old_rec else "")
        fam_name = (old_rec.get("family_name", "") if old_rec else "") or old_fam_cn_to_latin.get(fam_cn, "")

        py_init, py_full = compute_pinyin_fields(cn)
        z4_rows.append(
            {
                "scientific_name": sci,
                "common_name_cn": cn,
                "common_name_en": en,
                "order_name": ord_name,
                "order_cn": ord_cn,
                "family_name": fam_name,
                "family_cn": fam_cn,
                "pinyin_initials": py_init,
                "pinyin_full": py_full,
                "in_china": "1",
            }
        )
        z4_sci_keys.add(sci_low)
        z4_cn_set.add(cn)

        if eb_sci_low != sci_low:
            z4_eb_sci_targets.add(eb_sci_low)
            z4_alias_sci[eb_sci_low] = sci_low

        # Record legacy/AviList Chinese name aliases so existing user DB tags & searches still match Zheng 4th!
        if old_rec is not None:
            old_cn = (old_rec.get("common_name_cn") or "").strip()
            if old_cn and old_cn != cn and old_cn not in z4_cn_set:
                z4_alias_cn[old_cn] = sci_low
        pm_rec = pmap_species.get(eb_sci_low) or pmap_species.get(sci_low)
        if pm_rec is not None:
            av_cn = (pm_rec.get("a") or "").strip()
            if av_cn and av_cn != cn and av_cn not in z4_cn_set:
                z4_alias_cn[av_cn] = sci_low
            # Also sync platform_taxonomy_map with exact Zheng 4th `z` name and AviList target under BOTH keys
            # (never overwrite another Zheng 4th species's own `z` when lumped in AviList, e.g. Garrulax owstoni -> canorus)
            if eb_sci_low == sci_low or eb_sci_low not in all_z4_scis:
                pm_rec["z"] = cn
            if sci_low not in pmap_species:
                new_rec = dict(pm_rec)
                new_rec["z"] = cn
                pmap_species[sci_low] = new_rec
            else:
                pmap_species[sci_low]["z"] = cn
                if eb_sci_low != sci_low and eb_sci_low in pmap_species:
                    eb_rec = pmap_species[eb_sci_low]
                    pmap_species[sci_low]["s"] = eb_rec.get("s", pmap_species[sci_low].get("s", sci))
                    if eb_rec.get("e"):
                        pmap_species[sci_low]["e"] = eb_rec["e"]
                    if eb_rec.get("a"):
                        pmap_species[sci_low]["a"] = eb_rec["a"]
        else:
            pmap_species[sci_low] = {"s": sci, "e": en, "a": cn, "z": cn}

        # Ensure Zheng 4th Chinese name -> AviList sci redirect when Latin differs
        if eb_sci_low != sci_low and cn not in cn_splits:
            cn_splits[cn] = eb_sci_low

    # Remove any alias_cn that actually equals a real Zheng 4th species name (avoid hijacking real species)
    for real_cn in z4_cn_set:
        z4_alias_cn.pop(real_cn, None)

    # Append global non-China species without duplicating any Zheng 4th species or its AviList synonym
    global_rows: list[dict[str, str]] = []
    seen_global_sci: set[str] = set()
    for r in old_rows:
        sci = _norm_sci(r.get("scientific_name", ""))
        sci_low = sci.lower()
        cn = (r.get("common_name_cn") or "").strip()
        if not sci_low or sci_low in z4_sci_keys or sci_low in z4_eb_sci_targets or sci_low in seen_global_sci:
            continue
        if cn and cn in z4_cn_set:
            continue
        seen_global_sci.add(sci_low)
        out_r = dict(r)
        out_r["scientific_name"] = sci
        out_r["in_china"] = "0"
        global_rows.append(out_r)

    all_rows = z4_rows + global_rows
    fieldnames = [
        "scientific_name",
        "common_name_cn",
        "common_name_en",
        "order_name",
        "order_cn",
        "family_name",
        "family_cn",
        "pinyin_initials",
        "pinyin_full",
        "in_china",
    ]
    with TAXONOMY_CSV.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(all_rows)
    print(f"  -> Wrote {TAXONOMY_CSV} ({len(z4_rows)} China Zheng4 + {len(global_rows)} Global = {len(all_rows)} total)")

    print("[4/5] Updating data/platform_taxonomy_map.json.gz with Zheng 4th overrides & aliases...")
    pmap_payload["schema"] = "bird_gallery_platform_taxonomy_v3"
    pmap_payload["cn_splits"] = cn_splits
    pmap_payload["z4_alias_sci"] = z4_alias_sci
    pmap_payload["z4_alias_cn"] = z4_alias_cn
    pmap_payload["species"] = pmap_species
    raw_bytes = json.dumps(pmap_payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    with gzip.open(PLATFORM_MAP_GZ, "wb", compresslevel=9) as gz:
        gz.write(raw_bytes)
    print(
        f"  -> Wrote {PLATFORM_MAP_GZ} ({len(pmap_species)} species, "
        f"{len(z4_alias_sci)} sci aliases, {len(z4_alias_cn)} cn aliases, "
        f"{PLATFORM_MAP_GZ.stat().st_size / 1024:.1f} KB gzipped)"
    )

    print("[5/5] Recompiling data/taxonomy_cn.cache.bin...")
    cache_file = TAXONOMY_CSV.with_suffix(".cache.bin")
    if cache_file.exists():
        cache_file.unlink()
    mapper = TaxonomyMapper(TAXONOMY_CSV)
    mapper.save_binary_cache(TAXONOMY_CSV)
    print(f"  -> Compiled {cache_file} (total={len(mapper)}, china={mapper.china_species_count})")


if __name__ == "__main__":
    main()
