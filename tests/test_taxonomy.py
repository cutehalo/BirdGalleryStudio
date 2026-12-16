"""Unit tests for the expanded 11,000+ species TaxonomyMapper and Pinyin-initials fuzzy search."""

from pathlib import Path

from bird_gallery.taxonomy import (
    TAXONOMY_STANDARD_AVILIST,
    TAXONOMY_STANDARD_ZHENG4,
    TaxonomyMapper,
)


def test_builtin_taxonomy_loads_global_and_china_checklists() -> None:
    mapper = TaxonomyMapper()
    assert mapper.display_standard == TAXONOMY_STANDARD_AVILIST
    assert len(mapper) >= 10_000
    # Default AviList naming on the 1,508-species China checklist (26 orders, 115 families)
    cn_entries = mapper.all_entries(china_only=True)
    assert len(cn_entries) == 1508
    assert len({e.order_cn for e in cn_entries if e.order_cn}) == 26
    assert len({e.family_cn for e in cn_entries if e.family_cn}) == 115

    # Default (AviList) canonical names + transparent Zheng 4th alias lookup
    assert mapper.lookup_by_cn("日本鹰鸮") is not None and mapper.lookup_by_cn("日本鹰鸮").common_name_cn == "北鹰鸮"
    assert mapper.lookup_by_cn("灰鸻") is not None and mapper.lookup_by_cn("灰鸻").common_name_cn == "灰斑鸻"
    assert mapper.lookup_by_cn("黄斑苇鳽") is not None and mapper.lookup_by_cn("黄斑苇鳽").common_name_cn == "黄苇鳽"
    assert mapper.lookup("Ixobrychus sinensis") is not None and mapper.lookup("Ixobrychus sinensis").common_name_cn == "黄苇鳽"
    assert mapper.lookup("Botaurus sinensis") is not None and mapper.lookup("Botaurus sinensis").common_name_cn == "黄苇鳽"
    assert mapper.display_name_for("黄斑苇鳽") == "黄苇鳽"
    assert {"黄苇鳽", "黄斑苇鳽"}.issubset(set(mapper.aliases_for_cn("黄苇鳽")))

    # Switch live to Zheng 4th Edition: same 1,508 China species, names switch synchronously
    mapper.set_display_standard(TAXONOMY_STANDARD_ZHENG4)
    assert mapper.display_standard == TAXONOMY_STANDARD_ZHENG4
    cn_entries_z4 = mapper.all_entries(china_only=True)
    assert len(cn_entries_z4) == 1508
    assert len({e.order_cn for e in cn_entries_z4 if e.order_cn}) == 26
    assert len({e.family_cn for e in cn_entries_z4 if e.family_cn}) == 115
    assert mapper.lookup_by_cn("北鹰鸮") is not None and mapper.lookup_by_cn("北鹰鸮").common_name_cn == "日本鹰鸮"
    assert mapper.lookup_by_cn("灰斑鸻") is not None and mapper.lookup_by_cn("灰斑鸻").common_name_cn == "灰鸻"
    assert mapper.lookup_by_cn("黄苇鳽") is not None and mapper.lookup_by_cn("黄苇鳽").common_name_cn == "黄斑苇鳽"
    assert mapper.lookup("Botaurus sinensis") is not None and mapper.lookup("Botaurus sinensis").common_name_cn == "黄斑苇鳽"
    assert mapper.display_name_for("黄苇鳽") == "黄斑苇鳽"
    assert {"黄苇鳽", "黄斑苇鳽"}.issubset(set(mapper.aliases_for_cn("黄斑苇鳽")))

    # Switch back to AviList
    mapper.set_display_standard(TAXONOMY_STANDARD_AVILIST)
    assert len(mapper.all_entries(china_only=True)) == 1508

    kingfisher = mapper.lookup("Alcedo atthis")
    assert kingfisher is not None
    assert kingfisher.common_name_cn == "普通翠鸟"
    assert kingfisher.family_cn == "翠鸟科"
    assert kingfisher.pinyin_initials == "ptcn"
    assert kingfisher.in_china is True

    # Case-insensitive and underscore-normalized lookup
    assert mapper.lookup("alcedo_atthis") == kingfisher

    # Reverse lookup by Chinese name
    by_cn = mapper.lookup_by_cn("白头鹎")
    assert by_cn is not None
    assert by_cn.scientific_name == "Pycnonotus sinensis"

    # Keyword search across family and CN names
    herons = mapper.search("鹭科", limit=50)
    assert any(e.common_name_cn == "苍鹭" for e in herons)


def test_pinyin_initials_and_fuzzy_subsequence_search() -> None:
    mapper = TaxonomyMapper()

    # Exact initials match ranks #1 (including rare ornithological chars like 鹎, 䴙䴘, 琵鹭)
    assert mapper.search("ptcn", limit=5)[0].common_name_cn == "普通翠鸟"
    assert mapper.search("btb", limit=5)[0].common_name_cn == "白头鹎"
    assert mapper.search("hlpl", limit=5)[0].common_name_cn == "黑脸琵鹭"
    assert mapper.search("xpt", limit=5)[0].common_name_cn == "小䴙䴘"
    # Ornithological polyphone '长' -> 'chang' ('c')
    assert any(e.common_name_cn == "银喉长尾山雀" for e in mapper.search("yhcwsq", limit=5))

    # Full pinyin + lu/lv equivalence ('红翅绿鸠')
    lujiu = mapper.search("hongchilujiu", limit=5)
    assert any(e.common_name_cn == "红翅绿鸠" for e in lujiu)

    # Fuzzy subsequence on initials ('hlq' -> '红嘴蓝鹊 [hzlq]')
    fuzzy_res = mapper.search("hlq", limit=15)
    assert any(e.common_name_cn == "红嘴蓝鹊" for e in fuzzy_res)


def test_custom_csv_computes_pinyin_automatically(tmp_path: Path) -> None:
    custom_csv = tmp_path / "custom_birds.csv"
    custom_csv.write_text(
        "scientific_name,common_name_cn,common_name_en,order_cn,family_cn\n"
        "Cyanistes testbirdus,测试蓝山雀,Test Blue Tit,雀形目,山雀科\n",
        encoding="utf-8",
    )
    mapper = TaxonomyMapper(custom_csv)
    entry = mapper.lookup("Cyanistes testbirdus")
    assert entry is not None
    assert entry.common_name_cn == "测试蓝山雀"
    assert entry.pinyin_initials == "cslyq" or entry.pinyin_initials == "cslsq"
    assert mapper.search("cslsq", limit=3)[0].common_name_cn == "测试蓝山雀"
