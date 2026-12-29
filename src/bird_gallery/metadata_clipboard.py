"""Cross-photo metadata Copy / Paste engine (Ctrl+Shift+C / Ctrl+Shift+V).

Supports atomic, 800-chunked, UndoManager-compatible batch pasting of:
- Multi-species bird assignments (`photo_species` + primary summary columns)
- Birding location (name, province, city, eBird hotspot ID, and GPS coordinates)
- Custom trait tags (merge-append by default, or optional replace)
- Custom virtual albums (merge-append by default, or optional replace)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone

from bird_gallery.db import GalleryDatabase
from bird_gallery.models import PhotoRecord
from bird_gallery.taxonomy import TaxonomyMapper

METADATA_FIELD_SPECIES = "species"
METADATA_FIELD_LOCATION = "location"
METADATA_FIELD_TAGS = "tags"
METADATA_FIELD_ALBUMS = "albums"

ALL_METADATA_FIELDS: tuple[str, ...] = (
    METADATA_FIELD_SPECIES,
    METADATA_FIELD_LOCATION,
    METADATA_FIELD_TAGS,
    METADATA_FIELD_ALBUMS,
)

FIELD_LABELS: dict[str, str] = {
    METADATA_FIELD_SPECIES: "鸟种归类",
    METADATA_FIELD_LOCATION: "观鸟点与坐标",
    METADATA_FIELD_TAGS: "特征标签",
    METADATA_FIELD_ALBUMS: "个人相册",
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


@dataclass(slots=True)
class PhotoMetadataPayload:
    """In-memory clipboard snapshot copied from a source template photo."""

    source_file_name: str
    species_tuples: list[tuple[str, str, str, str, str]] = field(default_factory=list)
    location_name: str = ""
    location_province: str = ""
    location_city: str = ""
    ebird_loc_id: str | None = None
    gps_lat: float | None = None
    gps_lon: float | None = None
    tag_ids: list[int] = field(default_factory=list)
    tag_names: list[str] = field(default_factory=list)
    album_ids: list[int] = field(default_factory=list)
    album_names: list[str] = field(default_factory=list)
    selected_fields: set[str] = field(default_factory=set)
    replace_tags: bool = False
    replace_albums: bool = False

    def has_field_value(self, field_key: str) -> bool:
        if field_key == METADATA_FIELD_SPECIES:
            return bool(self.species_tuples)
        if field_key == METADATA_FIELD_LOCATION:
            return bool(
                self.location_name.strip()
                or self.location_province.strip()
                or self.location_city.strip()
                or (self.gps_lat is not None and self.gps_lon is not None)
            )
        if field_key == METADATA_FIELD_TAGS:
            return bool(self.tag_ids)
        if field_key == METADATA_FIELD_ALBUMS:
            return bool(self.album_ids)
        return False

    def field_preview(self, field_key: str, taxonomy: TaxonomyMapper | None = None) -> str:
        """Return a concise, human-friendly preview string for a single metadata field."""
        if field_key == METADATA_FIELD_SPECIES:
            if not self.species_tuples:
                return "未归类（空）"
            names = [
                taxonomy.display_name_for(t[0]) if taxonomy is not None else t[0]
                for t in self.species_tuples
            ]
            if len(names) <= 3:
                return " / ".join(names)
            return f"{' / '.join(names[:3])} 等 {len(names)} 种"

        if field_key == METADATA_FIELD_LOCATION:
            parts: list[str] = []
            if self.location_name.strip():
                parts.append(self.location_name.strip())
            admin = "·".join(x for x in (self.location_province.strip(), self.location_city.strip()) if x)
            if admin and admin not in self.location_name:
                parts.append(admin)
            if self.gps_lat is not None and self.gps_lon is not None:
                parts.append(f"GPS {self.gps_lat:.4f}, {self.gps_lon:.4f}")
            return " · ".join(parts) if parts else "未设置（空）"

        if field_key == METADATA_FIELD_TAGS:
            if not self.tag_names:
                return "无特征标签（空）"
            if len(self.tag_names) <= 4:
                return " · ".join(self.tag_names)
            return f"{' · '.join(self.tag_names[:4])} 等 {len(self.tag_names)} 项"

        if field_key == METADATA_FIELD_ALBUMS:
            if not self.album_names:
                return "未加入相册（空）"
            if len(self.album_names) <= 3:
                return "、".join(self.album_names)
            return f"{'、'.join(self.album_names[:3])} 等 {len(self.album_names)} 个"

        return ""

    def selected_labels(self) -> list[str]:
        return [FIELD_LABELS[k] for k in ALL_METADATA_FIELDS if k in self.selected_fields]

    def summary_text(self, taxonomy: TaxonomyMapper | None = None, *, max_len: int = 44) -> str:
        """Compact summary used in right-click menus, command palette, and toast feedback."""
        snippets: list[str] = []
        if METADATA_FIELD_SPECIES in self.selected_fields:
            if self.species_tuples:
                first_sp = self.species_tuples[0][0]
                if taxonomy is not None:
                    first_sp = taxonomy.display_name_for(first_sp)
                snippets.append(
                    f"{first_sp}+{len(self.species_tuples) - 1}"
                    if len(self.species_tuples) > 1
                    else first_sp
                )
            else:
                snippets.append("清空鸟种")
        if METADATA_FIELD_LOCATION in self.selected_fields:
            if self.location_name.strip():
                snippets.append(self.location_name.strip())
            elif self.location_city.strip() or self.location_province.strip():
                snippets.append(self.location_city.strip() or self.location_province.strip())
            elif self.gps_lat is not None and self.gps_lon is not None:
                snippets.append("GPS坐标")
            else:
                snippets.append("清空地点")
        if METADATA_FIELD_TAGS in self.selected_fields:
            if self.tag_names:
                snippets.append(f"{len(self.tag_names)}项标签")
            else:
                snippets.append("清空标签")
        if METADATA_FIELD_ALBUMS in self.selected_fields:
            if self.album_names:
                snippets.append(f"{len(self.album_names)}个相册")
            else:
                snippets.append("清空相册")

        text = " · ".join(snippets) if snippets else "未选择字段"
        if len(text) > max_len:
            text = text[: max_len - 1] + "…"
        return text


def extract_photo_metadata_payload(
    db: GalleryDatabase,
    photo: PhotoRecord,
    taxonomy: TaxonomyMapper | None = None,
) -> PhotoMetadataPayload:
    """Build a fresh `PhotoMetadataPayload` from *photo* (reading exact DB relations when indexed)."""
    species_tuples: list[tuple[str, str, str, str, str]] = []
    tag_ids: list[int] = []
    tag_names: list[str] = []
    album_ids: list[int] = []
    album_names: list[str] = []

    loc_name = (photo.location_name or "").strip()
    loc_prov = (photo.location_province or "").strip()
    loc_city = (photo.location_city or "").strip()
    ebird_id = photo.ebird_loc_id
    gps_lat = photo.exif.gps_lat
    gps_lon = photo.exif.gps_lon

    if photo.photo_id is not None:
        pid = int(photo.photo_id)
        with db.connect() as conn:
            row = conn.execute(
                """
                SELECT
                    location_name, location_province, location_city, ebird_loc_id,
                    gps_lat, gps_lon,
                    primary_common_name_cn, primary_scientific_name, primary_common_name_en,
                    primary_order_cn, primary_family_cn,
                    manual_common_name_cn, manual_scientific_name
                FROM photos WHERE id = ?
                """,
                (pid,),
            ).fetchone()
            if row is not None:
                loc_name = str(row["location_name"] or "").strip()
                loc_prov = str(row["location_province"] or "").strip()
                loc_city = str(row["location_city"] or "").strip()
                ebird_id = str(row["ebird_loc_id"]).strip() if row["ebird_loc_id"] else None
                gps_lat = float(row["gps_lat"]) if row["gps_lat"] is not None else None
                gps_lon = float(row["gps_lon"]) if row["gps_lon"] is not None else None

            sp_rows = conn.execute(
                """
                SELECT common_name_cn, scientific_name, common_name_en, order_cn, family_cn
                FROM photo_species WHERE photo_id = ? ORDER BY id ASC
                """,
                (pid,),
            ).fetchall()
            for sr in sp_rows:
                cn = str(sr["common_name_cn"] or "").strip()
                if cn:
                    species_tuples.append(
                        (
                            cn,
                            str(sr["scientific_name"] or "").strip(),
                            str(sr["common_name_en"] or "").strip(),
                            str(sr["order_cn"] or "").strip(),
                            str(sr["family_cn"] or "").strip(),
                        )
                    )

            if not species_tuples and row is not None:
                fallback_cn = str(row["manual_common_name_cn"] or row["primary_common_name_cn"] or "").strip()
                fallback_sci = str(row["manual_scientific_name"] or row["primary_scientific_name"] or "").strip()
                if fallback_cn or fallback_sci:
                    en = str(row["primary_common_name_en"] or "").strip()
                    ord_c = str(row["primary_order_cn"] or "").strip()
                    fam_c = str(row["primary_family_cn"] or "").strip()
                    if taxonomy is not None and (not fallback_sci or not ord_c):
                        entry = taxonomy.lookup_by_cn(fallback_cn) if fallback_cn else None
                        if entry is not None:
                            fallback_cn = fallback_cn or entry.common_name_cn
                            fallback_sci = fallback_sci or entry.scientific_name
                            en = en or entry.common_name_en
                            ord_c = ord_c or entry.order_cn
                            fam_c = fam_c or entry.family_cn
                    species_tuples.append((fallback_cn or fallback_sci, fallback_sci, en, ord_c, fam_c))

            for tr in conn.execute(
                """
                SELECT td.id, td.name
                FROM photo_tags pt
                JOIN tag_definitions td ON td.id = pt.tag_id
                WHERE pt.photo_id = ?
                ORDER BY td.sort_order ASC, td.id ASC
                """,
                (pid,),
            ).fetchall():
                tag_ids.append(int(tr["id"]))
                tag_names.append(str(tr["name"]))

            for ar in conn.execute(
                """
                SELECT a.id, a.name
                FROM album_photos ap
                JOIN albums a ON a.id = ap.album_id
                WHERE ap.photo_id = ?
                ORDER BY a.id ASC
                """,
                (pid,),
            ).fetchall():
                album_ids.append(int(ar["id"]))
                album_names.append(str(ar["name"]))
    else:
        # Un-indexed disk photo fallback
        if photo.has_assigned_species:
            for sp_cn in photo.all_species_cn:
                entry = taxonomy.lookup_by_cn(sp_cn) if taxonomy is not None else None
                if entry is not None:
                    species_tuples.append(
                        (
                            entry.common_name_cn,
                            entry.scientific_name,
                            entry.common_name_en,
                            entry.order_cn,
                            entry.family_cn,
                        )
                    )
                else:
                    species_tuples.append((sp_cn, photo.effective_scientific_name, "", "", ""))

    payload = PhotoMetadataPayload(
        source_file_name=photo.file_name,
        species_tuples=species_tuples,
        location_name=loc_name,
        location_province=loc_prov,
        location_city=loc_city,
        ebird_loc_id=ebird_id,
        gps_lat=gps_lat,
        gps_lon=gps_lon,
        tag_ids=tag_ids,
        tag_names=tag_names,
        album_ids=album_ids,
        album_names=album_names,
    )
    payload.selected_fields = {k for k in ALL_METADATA_FIELDS if payload.has_field_value(k)}
    return payload


def apply_photo_metadata_payload(
    db: GalleryDatabase,
    target_ids: list[int],
    payload: PhotoMetadataPayload,
) -> dict[str, int]:
    """Apply `payload.selected_fields` to all `target_ids` (chunked for 50k+ selections & Undo-safe)."""
    clean_ids = [int(pid) for pid in dict.fromkeys(target_ids) if pid is not None]
    fields = set(payload.selected_fields) & set(ALL_METADATA_FIELDS)
    if not clean_ids or not fields:
        return {"updated_count": 0, "fields_applied": 0}

    # 1. Bird species (supports single, multi-species co-occurrence, or explicit clear)
    if METADATA_FIELD_SPECIES in fields:
        db.batch_set_species_list(clean_ids, list(payload.species_tuples))

    # 2. Location (name + province + city + eBird ID + GPS if present on source)
    if METADATA_FIELD_LOCATION in fields:
        meta_kwargs: dict[str, object] = {
            "location_name": payload.location_name,
            "location_province": payload.location_province,
            "location_city": payload.location_city,
            "ebird_loc_id": payload.ebird_loc_id or "",
        }
        if payload.gps_lat is not None and payload.gps_lon is not None:
            meta_kwargs["set_lat"] = payload.gps_lat
            meta_kwargs["set_lon"] = payload.gps_lon
        db.batch_update_attributes(clean_ids, **meta_kwargs)  # type: ignore[arg-type]

    now = _utc_now()
    # 3. Custom trait tags (chunked 800; merge-append by default or replace when requested)
    if METADATA_FIELD_TAGS in fields:
        with db.connect() as conn:
            valid_tids = {
                int(r["id"]) for r in conn.execute("SELECT id FROM tag_definitions").fetchall()
            }
            live_tids = [tid for tid in dict.fromkeys(payload.tag_ids) if tid in valid_tids]
            if payload.replace_tags or not live_tids:
                for start in range(0, len(clean_ids), 800):
                    chunk = clean_ids[start : start + 800]
                    ph = ",".join("?" for _ in chunk)
                    conn.execute(f"DELETE FROM photo_tags WHERE photo_id IN ({ph})", chunk)
            if live_tids:
                rows = [(pid, tid, now) for pid in clean_ids for tid in live_tids]
                for start in range(0, len(rows), 2000):
                    conn.executemany(
                        "INSERT OR IGNORE INTO photo_tags (photo_id, tag_id, added_at) VALUES (?, ?, ?)",
                        rows[start : start + 2000],
                    )

    # 4. Custom virtual albums (chunked 800; merge-append by default or replace when requested)
    if METADATA_FIELD_ALBUMS in fields:
        with db.connect() as conn:
            valid_aids = {
                int(r["id"]) for r in conn.execute("SELECT id FROM albums").fetchall()
            }
            live_aids = [aid for aid in dict.fromkeys(payload.album_ids) if aid in valid_aids]
            if payload.replace_albums or not live_aids:
                for start in range(0, len(clean_ids), 800):
                    chunk = clean_ids[start : start + 800]
                    ph = ",".join("?" for _ in chunk)
                    conn.execute(f"DELETE FROM album_photos WHERE photo_id IN ({ph})", chunk)
            if live_aids:
                rows = [(aid, pid, now) for aid in live_aids for pid in clean_ids]
                for start in range(0, len(rows), 2000):
                    conn.executemany(
                        "INSERT OR IGNORE INTO album_photos (album_id, photo_id, added_at) VALUES (?, ?, ?)",
                        rows[start : start + 2000],
                    )

    return {"updated_count": len(clean_ids), "fields_applied": len(fields)}
