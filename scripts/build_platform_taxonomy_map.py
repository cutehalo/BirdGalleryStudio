"""Build compact offline BirdReport (Zheng 4th Ed.) <-> eBird (AviList) species name mapping bundle.

Fetches the live official eBird / AviList v2 species taxonomy (`en` + `zh_SIM`, 11,200+ species)
and merges authoritative Mainland China Zheng 4th Edition (`中国鸟类分类与分布名录 第四版`, 2023)
Chinese name overrides so BirdGalleryStudio can export accurate, zero-warning checklists to both:
  1. China Bird Watching Record Center (`birdreport.cn`, Zheng 4th Ed. `.xls`)
  2. eBird (`ebird.org`, AviList official eBird Record Format Extended `.csv`)
"""

from __future__ import annotations

import csv
import gzip
import io
import json
import re
import urllib.request
from pathlib import Path

# Curated authoritative Zheng 4th Ed. (中国鸟类分类与分布名录 第四版, 2023) Chinese names
# where local taxonomy_cn.csv or AviList zh_SIM uses a different canonical Chinese name.
ZHENG4_CN_OVERRIDES: dict[str, str] = {
    "botaurus sinensis": "黄斑苇鳽",
    "botaurus flavicollis": "黑鳽",
    "phasianus colchicus": "环颈雉",
    "batrachostomus hodgsoni": "黑顶蛙口夜鹰",
    "enicurus sinensis": "白额燕尾",
    "ardea coromanda": "牛背鹭",
    "bubulcus coromandus": "牛背鹭",
    "butorides atricapilla": "绿鹭",
    "chlidonias hybrida": "须浮鸥",
    "larus vegae": "西伯利亚银鸥",
    "threskiornis aethiopicus": "非洲白鹮",
    "porphyrio poliocephalus": "紫水鸡",
    "certhia familiaris": "旋木雀",
    "passer montanus": "麻雀",
    "fulica atra": "白骨顶",
    "mergellus albellus": "斑头秋沙鸭",
    "tetraophasis szechenyii": "黄喉雉鹑",
    "cuculus optatus": "东方中杜鹃",
    "burhinus oedicnemus": "石鸻",
    "numenius hudsonicus": "哈德森杓鹬",
    "gallinago hardwickii": "拉氏沙锥",
    "calidris subruficollis": "黄胸滨鹬",
    "gygis candida": "白燕鸥",
    "thalasseus bernsteini": "中华凤头燕鸥",
    "larus cachinnans": "里海银鸥",
    "hemiprocne coronata": "凤头雨燕",
    "apus apus": "普通雨燕",
    "ninox japonica": "北鹰鸮",
    "otus semitorques": "北领角鸮",
    "otus elegans": "琉球角鸮",
    "falco amurensis": "红脚隼",
    "nymphicus hollandicus": "鸡尾鹦鹉",
    "cacatua galerita": "葵花鹦鹉",
    "cacatua sulphurea": "小葵花鹦鹉",
    "myiopsitta monachus": "灰胸鹦哥",
    "pericrocotus speciosus": "赤红山椒鸟",
    "terpsiphone floris": "东南寿带",
    "cissa hypoleuca": "印支绿鹊",
    "cyanocorax yncas": "印加绿蓝鸦",
    "nucifraga hemispila": "星鸦",
    "melanocorypha bimaculata": "双斑百灵",
    "riparia chinensis": "灰喉沙燕",
    "hirundo javanica": "洋燕",
    "hirundo tahitica": "塔岛燕",
    "aegithalos iouschistos": "棕额长尾山雀",
    "horornis brunnescens": "喜山黄腹树莺",
    "phylloscopus affinis": "黄腹柳莺",
    "phylloscopus sindianus": "东方叽喳柳莺",
    "fulvetta striaticollis": "中华雀鹛",
    "spelaeornis reptatus": "灰腹鹩鹛",
    "pomatorhinus superciliaris": "剑嘴鹛",
    "graminicola striatus": "中华草鹛",
    "liocichla phoenicea": "灰头薮鹛",
    "sitta leucopsis": "喜山䴓",
    "sitta europaea": "普通䴓",
    "acridotheres leucocephalus": "红胸八哥",
    "acridotheres javanicus": "爪哇八哥",
    "zoothera aurea": "虎斑地鸫",
    "turdus atrogularis": "黑喉鸫",
    "turdus unicolor": "蒂氏鸫",
    "ficedula hodgsoni": "侏蓝姬鹟",
    "tarsiger johnstoniae": "台湾林鸲",
    "saxicola rubicola": "欧石䳭",
    "estrilda astrild": "梅花雀",
    "anthus rubescens": "美洲鹨",
    "carpodacus davidianus": "中华朱雀",
    "carpodacus pulcherrimus": "红眉朱雀",
    "carpodacus verreauxii": "点翅朱雀",
    "acanthis flammea": "白腰朱顶雀",
    "carduelis caniceps": "灰冠金翅雀",
    "carduelis carduelis": "红额金翅雀",
    "emberiza godlewskii": "灰眉岩鹀",
    "tachybaptus ruficollis": "小䴙䴘",
    "podiceps cristatus": "凤头䴙䴘",
    "podiceps nigricollis": "黑颈䴙䴘",
    "podiceps auritus": "角䴙䴘",
    "podiceps grisegena": "赤颈䴙䴘",
}

# China taxonomic splits where Zheng 4th Ed. / older local taxonomy_cn.csv still lists the
# pre-split scientific name, while China's population moved to a split scientific name in AviList/eBird
# (and the old scientific name now refers to an extra-limital species outside China).
ZHENG4_CN_TO_AVILIST_SCI: dict[str, str] = {
    "赤红山椒鸟": "pericrocotus speciosus",   # Scarlet Minivet (Pericrocotus flammeus is now SW India Orange Minivet 赤黄山椒鸟)
    "紫水鸡": "porphyrio poliocephalus",      # Gray-headed Swamphen (Porphyrio porphyrio is now Western Swamphen 西紫水鸡)
    "白燕鸥": "gygis candida",                # Blue-billed White-Tern (Gygis alba is now Atlantic White-Tern 黑嘴白燕鸥)
    "绿鹭": "butorides atricapilla",          # Little Heron (Butorides striata is now South American Striated Heron 南美绿鹭)
    "北美绿鹭": "butorides virescens",        # Green Heron (fixes local taxonomy_cn.csv swap with Butorides striata)
}

_PAREN_ALIAS_RE = re.compile(r"\s*[（(][^）)]*[）)]\s*$")


def _clean_avilist_cn(raw: str) -> str:
    """Keep primary AviList Chinese name clean (trim parenthetical alt aliases, take first before '/')."""
    s = (raw or "").strip()
    s = _PAREN_ALIAS_RE.sub("", s).strip()
    if "/" in s:
        s = s.split("/", 1)[0].strip()
    return s


def _fetch_ebird_taxonomy(locale: str) -> list[dict[str, str]]:
    url = f"https://api.ebird.org/v2/ref/taxonomy/ebird?fmt=csv&cat=species&locale={locale}"
    req = urllib.request.Request(url, headers={"User-Agent": "BirdGalleryStudio/1.2"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        raw_text = resp.read().decode("utf-8-sig")
    return list(csv.DictReader(io.StringIO(raw_text)))


def main() -> None:
    print("[1/3] Fetching live eBird / AviList English taxonomy...")
    en_rows = _fetch_ebird_taxonomy("en")
    print(f"  -> {len(en_rows)} species (en)")

    print("[2/3] Fetching live eBird / AviList Simplified Chinese (zh_SIM) taxonomy...")
    zh_rows = _fetch_ebird_taxonomy("zh_SIM")
    print(f"  -> {len(zh_rows)} species (zh_SIM)")

    zh_by_sci: dict[str, str] = {}
    for r in zh_rows:
        sci = (r.get("SCIENTIFIC_NAME") or "").strip()
        cn = (r.get("COMMON_NAME") or "").strip()
        if sci and cn:
            zh_by_sci[sci.lower()] = cn

    entries: dict[str, dict[str, str]] = {}
    for r in en_rows:
        sci = (r.get("SCIENTIFIC_NAME") or "").strip()
        en = (r.get("COMMON_NAME") or "").strip()
        if not sci or not en:
            continue
        key = sci.lower()
        raw_zh = zh_by_sci.get(key, "")
        clean_zh = _clean_avilist_cn(raw_zh)
        rec: dict[str, str] = {
            "s": sci,
            "e": en,
        }
        if clean_zh:
            rec["a"] = clean_zh
        if key in ZHENG4_CN_OVERRIDES:
            rec["z"] = ZHENG4_CN_OVERRIDES[key]
        entries[key] = rec

    # Ensure any override whose scientific name isn't in live eBird is still preserved
    for key, z4 in ZHENG4_CN_OVERRIDES.items():
        if key not in entries:
            entries[key] = {"s": key.capitalize(), "z": z4}

    out_path = Path(__file__).resolve().parents[1] / "data" / "platform_taxonomy_map.json.gz"
    payload = {
        "schema": "bird_gallery_platform_taxonomy_v2",
        "ebird_source": "eBird/AviList v2 live taxonomy (en + zh_SIM)",
        "birdreport_source": "China Bird Taxonomy & Distribution Checklist 4th Ed. (Zheng 2023)",
        "cn_splits": ZHENG4_CN_TO_AVILIST_SCI,
        "species": entries,
    }
    raw_bytes = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    with gzip.open(out_path, "wb", compresslevel=9) as gz:
        gz.write(raw_bytes)
    print(
        f"[3/3] Wrote {out_path} ({len(entries)} species, "
        f"{out_path.stat().st_size / 1024:.1f} KB gzipped, {len(raw_bytes) / 1024:.1f} KB raw)"
    )


if __name__ == "__main__":
    main()
