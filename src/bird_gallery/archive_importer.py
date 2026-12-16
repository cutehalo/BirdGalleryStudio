"""Smart Archive Importer for already-organized bird photo folders.

Fast folder-hierarchy matching (zero per-file EXIF I/O during scan):
1. Bird species from current folder or parent folder names (closest folder prioritized).
2. Registered favorite birding locations from folder names.
"""

from __future__ import annotations

import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from bird_gallery.catalog import CatalogService
from bird_gallery.image_io import discover_photos
from bird_gallery.models import FavoriteLocation
from bird_gallery.taxonomy import BIRDREPORT_SYNONYM_TO_SCI, TaxonEntry, TaxonomyMapper


@dataclass(slots=True)
class ArchivePreviewItem:
    """Single discovered photo with inferred species and registered favorite location."""

    file_path: Path
    rel_folder: str
    matched_species: list[TaxonEntry] = field(default_factory=list)
    species_source_folder: str = ""
    matched_favorite: FavoriteLocation | None = None
    location_source_folder: str = ""


@dataclass(slots=True)
class ArchiveImportSummary:
    """Result metrics after executing an organized archive import."""

    total_files: int = 0
    processed: int = 0
    updated_existing: int = 0
    species_filled: int = 0
    location_filled: int = 0
    failed: int = 0
    elapsed_seconds: float = 0.0
    errors: list[tuple[str, str]] = field(default_factory=list)


class OrganizedArchiveImporter:
    """Scans pre-organized photo folders, infers metadata from folder hierarchy, and imports into the library."""

    def __init__(self, catalog: CatalogService) -> None:
        self.catalog = catalog
        self.db = catalog.db
        self.taxonomy: TaxonomyMapper = catalog.taxonomy
        self._cn_by_first_char: dict[str, list[tuple[str, TaxonEntry]]] = defaultdict(list)
        self._build_species_matcher()

    def _build_species_matcher(self) -> None:
        """Build a fast longest-match Chinese bird name index (China species prioritized)."""
        seen_names: set[str] = set()
        entries = sorted(
            self.taxonomy.all_entries(),
            key=lambda e: (not e.in_china, -len(e.common_name_cn)),
        )
        for entry in entries:
            cn = entry.common_name_cn.strip()
            if len(cn) < 2 or cn in seen_names:
                continue
            seen_names.add(cn)
            self._cn_by_first_char[cn[0]].append((cn, entry))

        for syn_cn, target_sci in BIRDREPORT_SYNONYM_TO_SCI.items():
            if syn_cn.isascii() or len(syn_cn) < 2 or syn_cn in seen_names:
                continue
            entry = self.taxonomy.lookup(target_sci)
            if entry is not None:
                seen_names.add(syn_cn)
                self._cn_by_first_char[syn_cn[0]].append((syn_cn, entry))

        for ch in self._cn_by_first_char:
            self._cn_by_first_char[ch].sort(key=lambda pair: -len(pair[0]))

    def match_species_in_text(self, text: str) -> list[TaxonEntry]:
        """Extract all standard Chinese bird species names occurring in a folder name (longest-match)."""
        s = text.strip()
        if not s:
            return []
        exact = self.taxonomy.lookup_by_cn(s)
        if exact is not None:
            return [exact]

        found: list[TaxonEntry] = []
        seen_sci: set[str] = set()
        i = 0
        n = len(s)
        while i < n:
            cands = self._cn_by_first_char.get(s[i])
            matched_len = 0
            matched_entry: TaxonEntry | None = None
            if cands:
                for cn_name, entry in cands:
                    if s.startswith(cn_name, i):
                        matched_len = len(cn_name)
                        matched_entry = entry
                        break
            if matched_entry is not None and matched_len > 0:
                if matched_entry.scientific_name not in seen_sci:
                    seen_sci.add(matched_entry.scientific_name)
                    found.append(matched_entry)
                i += matched_len
            else:
                i += 1
        return found

    @staticmethod
    def _build_favorite_tokens(favorites: list[FavoriteLocation]) -> list[tuple[str, FavoriteLocation]]:
        """Build `(match_token, FavoriteLocation)` pairs sorted longest-first."""
        pairs: list[tuple[str, FavoriteLocation]] = []
        seen: set[tuple[str, int]] = set()
        for fav in favorites:
            raw_tokens = [fav.name.strip()]
            for sep in ("·", "-", "_", "/"):
                if sep in fav.name:
                    tail = fav.name.split(sep)[-1].strip()
                    if len(tail) >= 2:
                        raw_tokens.append(tail)
            for tok in raw_tokens:
                if len(tok) < 2:
                    continue
                key = (tok.lower(), fav.fav_id)
                if key not in seen:
                    seen.add(key)
                    pairs.append((tok, fav))
        pairs.sort(key=lambda x: -len(x[0]))
        return pairs

    @staticmethod
    def _match_favorite_in_folders(
        folder_names: list[str],
        fav_tokens: list[tuple[str, FavoriteLocation]],
    ) -> tuple[FavoriteLocation | None, str]:
        """Match the closest folder name against user's registered favorite birding locations."""
        if not fav_tokens:
            return None, ""
        for fname in folder_names:
            f_low = fname.lower()
            for tok, fav in fav_tokens:
                if tok.lower() in f_low:
                    return fav, fname
        return None, ""

    def scan_archive_folder(
        self,
        root_folder: str | Path,
        *,
        match_species: bool = True,
        match_location: bool = True,
        on_progress: Callable[[int, int, Path], None] | None = None,
    ) -> list[ArchivePreviewItem]:
        """Scan `root_folder` recursively and produce preview items using fast per-folder caching."""
        root_path = Path(root_folder).expanduser().resolve()
        files = discover_photos(
            root_path,
            recursive=True,
            include_raw=self.catalog.config.include_raw,
        )
        if not files:
            return []

        favorites = self.db.list_favorite_locations() if match_location else []
        fav_tokens = self._build_favorite_tokens(favorites)
        folder_chain_cache: dict[str, tuple[list[str], str]] = {}
        folder_species_cache: dict[str, tuple[list[TaxonEntry], str]] = {}
        folder_fav_cache: dict[str, tuple[FavoriteLocation | None, str]] = {}

        previews: list[ArchivePreviewItem] = []
        total = len(files)

        for idx, file_path in enumerate(files, start=1):
            if on_progress is not None and (idx == 1 or idx == total or idx % 50 == 0):
                on_progress(idx, total, file_path)

            folder_key = str(file_path.parent)
            if folder_key in folder_chain_cache:
                chain, rel_dir = folder_chain_cache[folder_key]
            else:
                chain = []
                cur = file_path.parent
                while True:
                    if cur.name:
                        chain.append(cur.name)
                    if cur == root_path or cur.parent == cur:
                        break
                    cur = cur.parent
                try:
                    rel_dir = str(file_path.parent.relative_to(root_path))
                    if rel_dir == ".":
                        rel_dir = root_path.name
                except ValueError:
                    rel_dir = file_path.parent.name
                folder_chain_cache[folder_key] = (chain, rel_dir)

            # 1. Priority: match bird species from current folder -> parent folders
            matched_sp: list[TaxonEntry] = []
            sp_src = ""
            if match_species:
                if folder_key in folder_species_cache:
                    matched_sp, sp_src = folder_species_cache[folder_key]
                else:
                    for fname in chain:
                        sp_hits = self.match_species_in_text(fname)
                        if sp_hits:
                            matched_sp = sp_hits
                            sp_src = fname
                            break
                    folder_species_cache[folder_key] = (matched_sp, sp_src)

            # 2. Match registered favorite birding spot from current folder -> parent folders
            matched_fav: FavoriteLocation | None = None
            loc_src = ""
            if match_location:
                if folder_key in folder_fav_cache:
                    matched_fav, loc_src = folder_fav_cache[folder_key]
                else:
                    matched_fav, loc_src = self._match_favorite_in_folders(chain, fav_tokens)
                    folder_fav_cache[folder_key] = (matched_fav, loc_src)

            previews.append(
                ArchivePreviewItem(
                    file_path=file_path,
                    rel_folder=rel_dir,
                    matched_species=matched_sp,
                    species_source_folder=sp_src,
                    matched_favorite=matched_fav,
                    location_source_folder=loc_src,
                )
            )

        return previews

    def commit_archive_import(
        self,
        root_folder: str | Path,
        items: list[ArchivePreviewItem],
        *,
        apply_species: bool = True,
        apply_location: bool = True,
        default_album_id: int | None = None,
        on_progress: Callable[[int, int, Path], None] | None = None,
        should_cancel: Callable[[], bool] | None = None,
    ) -> ArchiveImportSummary:
        """Import/upsert all preview items and apply inferred species and favorite locations."""
        started = time.perf_counter()
        root_path = Path(root_folder).expanduser().resolve()
        if root_path.is_dir():
            self.db.add_watched_folder(root_path)

        summary = ArchiveImportSummary(total_files=len(items))
        imported_ids: list[int] = []

        for idx, item in enumerate(items, start=1):
            if should_cancel and should_cancel():
                break
            if on_progress is not None:
                on_progress(idx, summary.total_files, item.file_path)

            try:
                existing = self.db.get_photo_by_path(str(item.file_path))
                if existing is not None and existing.photo_id is not None:
                    photo_id = existing.photo_id
                    summary.updated_existing += 1
                else:
                    default_loc_name = item.matched_favorite.name if (apply_location and item.matched_favorite) else ""
                    rec = self.catalog.import_single_file(
                        item.file_path,
                        default_location=default_loc_name,
                    )
                    if rec.photo_id is None:
                        continue
                    photo_id = rec.photo_id
                    summary.processed += 1

                imported_ids.append(photo_id)

                if apply_species and item.matched_species:
                    sp_tuples = [
                        (
                            t.common_name_cn,
                            t.scientific_name,
                            t.common_name_en,
                            t.order_cn,
                            t.family_cn,
                        )
                        for t in item.matched_species
                    ]
                    self.db.batch_set_species_list([photo_id], sp_tuples)
                    summary.species_filled += 1

                if apply_location and item.matched_favorite is not None:
                    fav = item.matched_favorite
                    self.db.batch_update_attributes(
                        [photo_id],
                        location_name=fav.name,
                        location_province=fav.province or None,
                        location_city=fav.city or None,
                        ebird_loc_id=fav.ebird_loc_id or None,
                        fallback_lat=fav.lat,
                        fallback_lon=fav.lng,
                    )
                    summary.location_filled += 1
            except Exception as exc:
                summary.failed += 1
                summary.errors.append((str(item.file_path), str(exc)))

        if default_album_id is not None and imported_ids:
            self.db.add_photos_to_album(default_album_id, imported_ids)

        summary.elapsed_seconds = round(time.perf_counter() - started, 2)
        return summary
