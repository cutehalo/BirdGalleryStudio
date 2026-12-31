"""Catalog maintenance helpers: scan & clean missing source photo records safely."""

from __future__ import annotations

import os
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

from bird_gallery.db import GalleryDatabase
from bird_gallery.models import PhotoRecord
from bird_gallery.paths import relocate_thumbnail_path


@dataclass(frozen=True, slots=True)
class MissingPhotoRecord:
    """Represents a catalog photo whose original file is currently missing on disk."""

    photo_id: int
    file_path: str
    folder_path: str
    file_name: str
    taken_date: str
    species_cn: str
    thumbnail_path: str | None
    volume_mounted: bool


@dataclass(frozen=True, slots=True)
class MissingScanSummary:
    """Result of auditing the entire catalog for missing source files."""

    total_checked: int
    missing_records: list[MissingPhotoRecord]
    mounted_missing_count: int
    unmounted_missing_count: int
    elapsed_ms: float
    cancelled: bool = False


@dataclass(frozen=True, slots=True)
class CleanupResult:
    """Summary of cleaned database records and cached thumbnails."""

    removed_db_count: int
    removed_thumb_count: int
    removed_photo_ids: list[int]
    removed_file_paths: list[str]


def _volume_root_key(file_path: str | Path) -> str:
    p = Path(str(file_path))
    if os.name == "nt":
        anchor = p.anchor
        return anchor if anchor else ""
    parts = p.parts
    if sys.platform == "darwin" and len(parts) >= 3 and parts[0] == "/" and parts[1] == "Volumes":
        return str(Path("/Volumes", parts[2]))
    if len(parts) >= 5 and parts[0] == "/" and parts[1] == "run" and parts[2] == "media":
        return str(Path("/", "run", "media", parts[3], parts[4]))
    if len(parts) >= 4 and parts[0] == "/" and parts[1] == "media":
        return str(Path("/", "media", parts[2], parts[3]))
    if len(parts) >= 3 and parts[0] == "/" and parts[1] == "mnt":
        return str(Path("/", "mnt", parts[2]))
    return "/"


def is_volume_mounted(file_path: str | Path) -> bool:
    """Return True if the host drive/volume containing *file_path* is currently mounted/reachable."""
    root = _volume_root_key(file_path)
    if not root or root == "/":
        return True
    try:
        if os.name == "nt":
            return os.path.exists(root)
        if not os.path.exists(root):
            return False
        # On POSIX removable/external mount paths (/Volumes/*, /mnt/*, /media/*, /run/media/*),
        # persistent empty mount-point directories still exist when offline; require actual mount.
        if os.path.ismount(root):
            return True
        # Handle /media/<vol> (1-level mount) when _volume_root_key took /media/<user>/<vol>
        parent = os.path.dirname(root)
        if parent and parent != "/" and os.path.ismount(parent):
            return True
        return False
    except OSError:
        return False


def scan_missing_catalog_photos(
    db: GalleryDatabase,
    *,
    progress_cb: Callable[[int, int], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> MissingScanSummary:
    """Audit all indexed photos in *db* and return records whose source files do not exist on disk."""
    t0 = time.perf_counter()
    rows = db.list_photo_paths_for_audit()
    total = len(rows)
    missing: list[MissingPhotoRecord] = []
    volume_cache: dict[str, bool] = {}
    mounted_cnt = 0
    unmounted_cnt = 0
    cancelled = False

    for idx, row in enumerate(rows, start=1):
        if cancel_event is not None and cancel_event.is_set():
            cancelled = True
            break
        fp = str(row["file_path"] or "")
        exists = False
        if fp:
            try:
                exists = os.path.isfile(fp)
            except OSError:
                exists = False
        if not exists:
            vkey = _volume_root_key(fp)
            if vkey not in volume_cache:
                volume_cache[vkey] = is_volume_mounted(fp)
            mounted = volume_cache[vkey]
            if mounted:
                mounted_cnt += 1
            else:
                unmounted_cnt += 1
            missing.append(
                MissingPhotoRecord(
                    photo_id=int(row["photo_id"]),
                    file_path=fp,
                    folder_path=str(row["folder_path"] or ""),
                    file_name=str(row["file_name"] or Path(fp).name),
                    taken_date=str(row["taken_date"] or ""),
                    species_cn=str(row["species_cn"] or ""),
                    thumbnail_path=str(row["thumbnail_path"]) if row["thumbnail_path"] else None,
                    volume_mounted=mounted,
                )
            )
        if progress_cb is not None and (idx % 200 == 0 or idx == total):
            progress_cb(idx, total)

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return MissingScanSummary(
        total_checked=idx if cancelled and total > 0 else total,
        missing_records=missing,
        mounted_missing_count=mounted_cnt,
        unmounted_missing_count=unmounted_cnt,
        elapsed_ms=elapsed_ms,
        cancelled=cancelled,
    )


def _safe_unlink_cached_thumbnail(thumb_path: str | None, thumb_dir: Path | None) -> bool:
    """Remove a cached thumbnail only when it resides safely inside *thumb_dir*."""
    if not thumb_path or thumb_dir is None:
        return False
    try:
        active_dir = thumb_dir.resolve()
        resolved_str = relocate_thumbnail_path(thumb_path, thumbnail_dir=active_dir) or thumb_path
        tp = Path(resolved_str).resolve()
        if not tp.is_relative_to(active_dir):
            return False
        if tp.is_file():
            tp.unlink(missing_ok=True)
            return True
    except OSError:
        return False
    return False


def cleanup_missing_photo_records(
    db: GalleryDatabase,
    records: Iterable[MissingPhotoRecord | PhotoRecord],
    *,
    thumb_dir: Path | None = None,
) -> CleanupResult:
    """Remove selected stale photo records from *db* and delete their orphaned cached thumbnails."""
    photo_ids: list[int] = []
    file_paths: list[str] = []
    thumb_paths: list[str | None] = []
    seen_ids: set[int] = set()

    for rec in records:
        pid = rec.photo_id
        if pid is None:
            continue
        pid_int = int(pid)
        if pid_int in seen_ids:
            continue
        seen_ids.add(pid_int)
        photo_ids.append(pid_int)
        file_paths.append(str(rec.file_path))
        thumb_paths.append(rec.thumbnail_path)

    if not photo_ids:
        return CleanupResult(
            removed_db_count=0,
            removed_thumb_count=0,
            removed_photo_ids=[],
            removed_file_paths=[],
        )

    removed_db = db.delete_photos(photo_ids)
    removed_thumbs = 0
    for tp in thumb_paths:
        if _safe_unlink_cached_thumbnail(tp, thumb_dir):
            removed_thumbs += 1

    return CleanupResult(
        removed_db_count=removed_db,
        removed_thumb_count=removed_thumbs,
        removed_photo_ids=photo_ids,
        removed_file_paths=file_paths,
    )


def partition_missing_opened_records(
    photo: PhotoRecord,
    *,
    stack_members: Iterable[PhotoRecord] | None = None,
) -> tuple[list[PhotoRecord], list[PhotoRecord]]:
    """Inspect a manually opened photo (and optional stacked JPG+RAW siblings) for missing files.

    Returns `(mounted_missing, unmounted_missing)` containing only indexed records (`photo_id is not None`).
    """
    candidates: list[PhotoRecord] = []
    seen_paths: set[str] = set()
    for rec in (photo, *(stack_members or ())):
        if rec.file_path in seen_paths:
            continue
        seen_paths.add(rec.file_path)
        candidates.append(rec)

    mounted_missing: list[PhotoRecord] = []
    unmounted_missing: list[PhotoRecord] = []
    for rec in candidates:
        if rec.photo_id is None:
            continue
        fp = rec.file_path or ""
        try:
            exists = bool(fp) and os.path.isfile(fp)
        except OSError:
            exists = False
        if not exists:
            if is_volume_mounted(fp):
                mounted_missing.append(rec)
            else:
                unmounted_missing.append(rec)

    return mounted_missing, unmounted_missing
