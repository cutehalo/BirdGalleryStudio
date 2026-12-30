"""Phylogenetic species sorting (Order -> Family -> Species) for bird photo galleries.

Rules:
- If NO photo in the current list/directory has an assigned species, return the original order untouched.
- If SOME photos have assigned species and others do not, place classified photos FIRST (sorted by
  canonical Order -> Family -> Species sequence from taxonomy_cn.csv), followed by unclassified photos
  in their original relative order.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from bird_gallery.models import PhotoRecord
from bird_gallery.taxonomy import TaxonomyMapper


@dataclass(frozen=True, slots=True)
class SpeciesTaxonomyRankMaps:
    order_rank: dict[str, int]
    family_rank: dict[str, int]
    species_cn_rank: dict[str, int]
    species_sci_rank: dict[str, int]


def build_taxonomy_rank_maps(taxonomy: TaxonomyMapper | None) -> SpeciesTaxonomyRankMaps:
    """Build O(1) phylogenetic rank lookup tables (Order -> Family -> Species) from TaxonomyMapper."""
    order_rank: dict[str, int] = {}
    family_rank: dict[str, int] = {}
    species_cn_rank: dict[str, int] = {}
    species_sci_rank: dict[str, int] = {}

    if taxonomy is None:
        return SpeciesTaxonomyRankMaps(order_rank, family_rank, species_cn_rank, species_sci_rank)

    entries = list(getattr(taxonomy, "_by_scientific", {}).values())
    for idx, entry in enumerate(entries):
        if entry.order_cn and entry.order_cn not in order_rank:
            order_rank[entry.order_cn] = len(order_rank)
        if entry.family_cn and entry.family_cn not in family_rank:
            family_rank[entry.family_cn] = len(family_rank)
        if entry.common_name_cn and entry.common_name_cn not in species_cn_rank:
            species_cn_rank[entry.common_name_cn] = idx
        sci_low = (entry.scientific_name or "").strip().lower()
        if sci_low and sci_low not in species_sci_rank:
            species_sci_rank[sci_low] = idx

    return SpeciesTaxonomyRankMaps(order_rank, family_rank, species_cn_rank, species_sci_rank)


def resolve_photo_species_info(
    photo: PhotoRecord,
    taxonomy: TaxonomyMapper | None = None,
) -> tuple[str, str, str, str]:
    """Return `(species_cn, scientific_name, order_cn, family_cn)` for a photo, or empty strings if unclassified."""
    if not photo.has_assigned_species:
        return ("", "", "", "")
    sp_cn = (photo.effective_common_name_cn or "").strip()
    sp_sci = (photo.effective_scientific_name or "").strip()
    if sp_cn == "未知鸟种":
        sp_cn = ""
    if not sp_cn and not sp_sci:
        return ("", "", "", "")

    order_cn = (photo.primary_order_cn or "").strip()
    family_cn = (photo.primary_family_cn or "").strip()

    if taxonomy is not None and (not order_cn or not family_cn or not sp_cn or not sp_sci):
        taxon = (taxonomy.lookup(sp_sci) if sp_sci else None) or (taxonomy.lookup_by_cn(sp_cn) if sp_cn else None)
        if taxon is not None:
            if not sp_cn:
                sp_cn = taxon.common_name_cn
            if not sp_sci:
                sp_sci = taxon.scientific_name
            if not order_cn:
                order_cn = taxon.order_cn
            if not family_cn:
                family_cn = taxon.family_cn

    if not sp_cn:
        sp_cn = sp_sci
    return (sp_cn, sp_sci, order_cn, family_cn)


def sort_photos_by_species_taxonomy(
    records: Sequence[PhotoRecord],
    taxonomy: TaxonomyMapper | None = None,
    *,
    rank_maps: SpeciesTaxonomyRankMaps | None = None,
) -> list[PhotoRecord]:
    """Sort *records* by bird taxonomy (Order -> Family -> Species), putting classified photos first.

    - If zero records have a species assigned, returns `list(records)` completely unchanged.
    - If partially classified, classified records come first in phylogenetic Order -> Family -> Species order,
      and unclassified records follow in their original relative order.
    """
    if not records:
        return []

    classified: list[tuple[int, PhotoRecord, tuple[str, str, str, str]]] = []
    unclassified: list[PhotoRecord] = []

    for orig_idx, rec in enumerate(records):
        info = resolve_photo_species_info(rec, taxonomy)
        if info[0]:
            classified.append((orig_idx, rec, info))
        else:
            unclassified.append(rec)

    if not classified:
        return list(records)

    ranks = rank_maps if rank_maps is not None else build_taxonomy_rank_maps(taxonomy)
    INF = 10**9

    def _key(item: tuple[int, PhotoRecord, tuple[str, str, str, str]]):
        orig_idx, _rec, (sp_cn, sp_sci, order_cn, family_cn) = item
        o_rk = ranks.order_rank.get(order_cn, INF) if order_cn else INF
        f_rk = ranks.family_rank.get(family_cn, INF) if family_cn else INF
        s_rk = ranks.species_sci_rank.get(sp_sci.lower(), ranks.species_cn_rank.get(sp_cn, INF))
        return (o_rk, order_cn, f_rk, family_cn, s_rk, sp_cn, orig_idx)

    classified.sort(key=_key)
    return [rec for _idx, rec, _info in classified] + unclassified
