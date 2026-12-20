"""Background QThread workers with safe lifecycle management (never blocks the Qt GUI thread)."""

from __future__ import annotations

import hashlib
import os
import threading
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, as_completed, wait
from pathlib import Path

from PySide6.QtCore import QObject, QSize, QThread, Qt, Signal
from PySide6.QtGui import QImage, QImageReader

from bird_gallery.catalog import CatalogService
from bird_gallery.config import (
    ALL_SUPPORTED_EXTENSIONS,
    EngineConfig,
)
from bird_gallery.db import GalleryDatabase
from bird_gallery.image_io import (
    extract_burst_exif,
    extract_exif,
    is_raw_file,
    load_preview_image,
    save_thumbnail,
)
from bird_gallery.models import ExifMetadata, FilterQuery, PhotoRecord, ScanSummary
from bird_gallery.taxonomy import TaxonomyMapper


class WorkerTracker(QObject):
    """Keeps Python references to running QThreads until they naturally finish.

    Prevents Qt6's fatal `QThread: Destroyed while thread is still running` crash/hang
    when a user rapidly clicks through multiple folders or photos without waiting.
    """

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._active: set[QThread] = set()

    def start(self, worker: QThread) -> None:
        self._active.add(worker)
        worker.finished.connect(lambda w=worker: self._cleanup(w))
        worker.start()

    def _cleanup(self, worker: QThread) -> None:
        self._active.discard(worker)
        worker.deleteLater()

    def cancel_all(self) -> None:
        for w in list(self._active):
            if hasattr(w, "cancel"):
                w.cancel()


def _pil_to_qimage_scaled(path: Path, box_size: int) -> QImage | None:
    img = load_preview_image(path, max_edge=max(384, box_size * 2))
    rgb = img.convert("RGB")
    raw_bytes = rgb.tobytes("raw", "RGB")
    qimg = QImage(
        raw_bytes,
        rgb.width,
        rgb.height,
        rgb.width * 3,
        QImage.Format.Format_RGB888,
    ).copy()
    return qimg.scaled(
        box_size,
        box_size,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )


class ImportFolderWorker(QThread):
    """Imports photos & RAW previews into SQLite on a background thread."""

    progress_changed = Signal(int, int, str)  # current, total, status_text
    import_finished = Signal(object)  # ScanSummary
    import_failed = Signal(str)

    def __init__(
        self,
        db_path: Path,
        thumbnail_dir: Path,
        source_folder: Path,
        *,
        default_location: str = "",
        default_album_id: int | None = None,
        force_reimport: bool = False,
    ) -> None:
        super().__init__()
        self.db_path = db_path
        self.thumbnail_dir = thumbnail_dir
        self.source_folder = source_folder
        self.default_location = default_location
        self.default_album_id = default_album_id
        self.force_reimport = force_reimport
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        try:
            cfg = EngineConfig(db_path=self.db_path, thumbnail_dir=self.thumbnail_dir)
            db = GalleryDatabase(self.db_path)
            catalog = CatalogService(db, TaxonomyMapper(), cfg)

            def _on_progress(idx: int, total: int, path: Path, _rec: object, err: str | None) -> None:
                if err == "skipped":
                    msg = f"跳过未变文件: {path.name}"
                elif err:
                    msg = f"读取失败: {path.name}"
                else:
                    msg = f"正在提取预览与EXIF: {path.name}"
                self.progress_changed.emit(idx, total, msg)

            summary: ScanSummary = catalog.import_folder(
                self.source_folder,
                default_location=self.default_location,
                default_album_id=self.default_album_id,
                force_reimport=self.force_reimport,
                on_progress=_on_progress,
                should_cancel=lambda: self._cancelled,
            )
            self.import_finished.emit(summary)
        except Exception as exc:
            self.import_failed.emit(str(exc))


class DiskFolderScanWorker(QThread):
    """Scans a disk folder off the UI thread using fast Win32 os.scandir."""

    folder_scanned = Signal(int, str, object, int)  # request_id, folder_path, list[PhotoRecord], total_count
    scan_failed = Signal(int, str, str)

    def __init__(
        self,
        request_id: int,
        folder: Path,
        db_path: Path,
        max_items: int = 500,
    ) -> None:
        super().__init__()
        self.request_id = request_id
        self.folder = folder
        self.db_path = db_path
        self.max_items = max_items
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        try:
            entries: list[tuple[str, str, int, float]] = []
            total_supported = 0

            with os.scandir(self.folder) as it:
                for entry in it:
                    if self._cancelled:
                        return
                    try:
                        if not entry.is_file(follow_symlinks=False):
                            continue
                        ext = os.path.splitext(entry.name)[1].lower()
                        if ext not in ALL_SUPPORTED_EXTENSIONS:
                            continue
                        total_supported += 1
                        st = entry.stat(follow_symlinks=False)
                        entries.append((entry.name, entry.path, st.st_size, st.st_mtime))
                    except OSError:
                        continue

            if self._cancelled:
                return

            entries.sort(key=lambda x: x[0].lower())
            entries = entries[: self.max_items]

            db = GalleryDatabase(self.db_path)
            norm_folder = str(self.folder.resolve())
            existing_rows = db.query_photos(
                FilterQuery(
                    folder_path=norm_folder,
                    include_subfolders=False,
                    include_rejected=True,
                    limit=max(2000, self.max_items * 2),
                )
            )
            by_name = {r.file_name.lower(): r for r in existing_rows}

            records: list[PhotoRecord] = []
            for fname, fpath, fsize, fmtime in entries:
                if self._cancelled:
                    return
                matched = by_name.get(fname.lower())
                if matched is not None:
                    records.append(matched)
                else:
                    p_obj = Path(fpath)
                    records.append(
                        PhotoRecord(
                            file_path=str(p_obj),
                            folder_path=norm_folder,
                            file_name=fname,
                            file_ext=p_obj.suffix.lower(),
                            file_size=fsize,
                            file_mtime=fmtime,
                            is_raw=is_raw_file(p_obj),
                        )
                    )

            if not self._cancelled:
                self.folder_scanned.emit(self.request_id, norm_folder, records, total_supported)
        except Exception as exc:
            if not self._cancelled:
                self.scan_failed.emit(self.request_id, str(self.folder), str(exc))


def _read_scaled_qimage_fast(path_str: str, box_size: int) -> QImage | None:
    """Decode JPEG/PNG/WebP directly at target resolution via QImageReader (4-8x faster DCT decode)."""
    reader = QImageReader(path_str)
    reader.setAutoTransform(True)
    orig_sz = reader.size()
    if orig_sz.isValid() and orig_sz.width() > 0 and orig_sz.height() > 0:
        target_sz = orig_sz.scaled(box_size, box_size, Qt.AspectRatioMode.KeepAspectRatio)
        if target_sz.width() > 0 and target_sz.height() > 0 and (
            target_sz.width() < orig_sz.width() or target_sz.height() < orig_sz.height()
        ):
            reader.setScaledSize(target_sz)
    qimg = reader.read()
    if qimg.isNull():
        return None
    if qimg.width() > box_size or qimg.height() > box_size:
        qimg = qimg.scaled(
            box_size,
            box_size,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    return qimg


class ThumbnailStreamWorker(QThread):
    """Multi-core, viewport-prioritized thumbnail decoder using fast QImageReader DCT scaling.

    1. Prioritizes visible viewport rows first (and re-prioritizes dynamically as the user scrolls).
    2. Decodes across 2-6 worker threads in parallel (C++ Qt/libjpeg releases the GIL).
    3. Never degrades original photo quality; only accelerates grid card preview decoding.
    """

    batch_ready = Signal(int, object)  # request_id, list[tuple[int, str, QImage]] -> (row_idx, thumb_path, qimg)

    def __init__(
        self,
        request_id: int,
        tasks: list[tuple[int, str, str | None]],  # (row_idx, file_path, existing_thumb_path)
        box_size: int,
        disk_cache_dir: Path,
        batch_size: int = 8,
        priority_range: tuple[int, int] = (0, 36),
    ) -> None:
        super().__init__()
        self.request_id = request_id
        self.tasks = tasks
        self.box_size = box_size
        self.disk_cache_dir = disk_cache_dir
        self.batch_size = batch_size
        self._cancelled = False
        self._prio_lock = threading.Lock()
        self._prio_start = max(0, int(priority_range[0]))
        self._prio_end = max(self._prio_start, int(priority_range[1]))

    def set_priority_range(self, start_row: int, end_row: int) -> None:
        with self._prio_lock:
            self._prio_start = max(0, int(start_row) - 8)
            self._prio_end = max(self._prio_start, int(end_row) + 24)

    def cancel(self) -> None:
        self._cancelled = True

    def _cached_disk_thumb_path(self, source_file: str) -> Path:
        key = hashlib.sha1(source_file.encode("utf-8")).hexdigest()[:16]
        return self.disk_cache_dir / f"{key}.jpg"

    def _decode_one(self, task: tuple[int, str, str | None]) -> tuple[int, str, QImage] | None:
        if self._cancelled:
            return None
        row_idx, file_path, thumb_path = task
        try:
            resolved_thumb = ""
            qimg: QImage | None = None

            # Case A: Existing catalog thumbnail (fast DCT-scaled QImageReader decode, with portable relocation)
            if thumb_path:
                from bird_gallery.paths import relocate_thumbnail_path

                relocated = relocate_thumbnail_path(thumb_path, thumbnail_dir=self.disk_cache_dir.parent)
                if relocated is not None:
                    qimg = _read_scaled_qimage_fast(str(relocated), self.box_size)
                    if qimg is not None:
                        resolved_thumb = str(relocated)

            # Case B: Previously cached disk-browser preview thumbnail
            if qimg is None:
                cached = self._cached_disk_thumb_path(file_path)
                if cached.exists():
                    qimg = _read_scaled_qimage_fast(str(cached), self.box_size)
                    if qimg is not None:
                        resolved_thumb = str(cached)

            # Case C: Decode original image/RAW preview off-thread and save compact 384px cache
            if qimg is None and os.path.exists(file_path):
                src_p = Path(file_path)
                pil_img = load_preview_image(src_p, max_edge=384)
                saved_thumb = save_thumbnail(pil_img, src_p, self.disk_cache_dir, max_size=384)
                resolved_thumb = str(saved_thumb)
                rgb = pil_img.convert("RGB")
                raw_bytes = rgb.tobytes("raw", "RGB")
                tmp = QImage(
                    raw_bytes,
                    rgb.width,
                    rgb.height,
                    rgb.width * 3,
                    QImage.Format.Format_RGB888,
                ).copy()
                qimg = tmp.scaled(
                    self.box_size,
                    self.box_size,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )

            if qimg is not None and not qimg.isNull():
                return (row_idx, resolved_thumb, qimg)
        except Exception:
            return None
        return None

    def _pop_next_task(self, remaining: dict[int, tuple[int, str, str | None]]) -> tuple[int, str, str | None] | None:
        if not remaining:
            return None
        with self._prio_lock:
            p_start, p_end = self._prio_start, self._prio_end
        # Pick any pending task inside the visible viewport window first
        for r in range(p_start, p_end + 1):
            t = remaining.pop(r, None)
            if t is not None:
                return t
        # Otherwise pick the earliest remaining row
        first_key = next(iter(remaining))
        return remaining.pop(first_key)

    def run(self) -> None:
        self.disk_cache_dir.mkdir(parents=True, exist_ok=True)
        if not self.tasks or self._cancelled:
            return

        remaining: dict[int, tuple[int, str, str | None]] = {t[0]: t for t in self.tasks}
        max_workers = min(6, max(2, (os.cpu_count() or 4) // 2 + 1), len(remaining))
        batch: list[tuple[int, str, QImage]] = []

        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            in_flight: set = set()
            max_in_flight = max_workers * 2

            def _refill() -> None:
                while len(in_flight) < max_in_flight and remaining and not self._cancelled:
                    nxt = self._pop_next_task(remaining)
                    if nxt is None:
                        break
                    in_flight.add(pool.submit(self._decode_one, nxt))

            _refill()
            while in_flight and not self._cancelled:
                done, in_flight = wait(in_flight, timeout=0.05, return_when=FIRST_COMPLETED)
                for fut in done:
                    res = fut.result()
                    if res is not None:
                        batch.append(res)
                if len(batch) >= self.batch_size:
                    if self._cancelled:
                        return
                    self.batch_ready.emit(self.request_id, batch)
                    batch = []
                _refill()

        if batch and not self._cancelled:
            self.batch_ready.emit(self.request_id, batch)


class HighResPreviewWorker(QThread):
    """Asynchronously decodes a full-resolution original image or RAW preview into a QImage.

    Uses Qt's native C++ QImageReader (libjpeg-turbo / libpng) for standard images for 3-5x faster
    full-resolution decoding, falling back to PIL / rawpy for camera RAW and uncommon formats.
    """

    image_loaded = Signal(int, str, QImage, int, int, bool)  # req_id, path, qimg, orig_w, orig_h, is_full_raw
    load_failed = Signal(int, str, str)

    def __init__(
        self,
        request_id: int,
        file_path: Path,
        max_edge: int | None = None,
        *,
        full_raw: bool = False,
    ) -> None:
        super().__init__()
        self.request_id = request_id
        self.file_path = file_path
        self.max_edge = max_edge
        self.full_raw = full_raw
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def _try_fast_qt_decode(self) -> QImage | None:
        """Fast C++ decode for JPEG/PNG/WEBP/BMP/GIF/TIFF with EXIF auto-orientation."""
        if is_raw_file(self.file_path):
            return None
        reader = QImageReader(str(self.file_path))
        reader.setAutoTransform(True)
        if not reader.canRead():
            return None
        if self.max_edge is not None:
            sz = reader.size()
            if sz.isValid() and max(sz.width(), sz.height()) > self.max_edge:
                scaled_sz = sz.scaled(
                    QSize(self.max_edge, self.max_edge),
                    Qt.AspectRatioMode.KeepAspectRatio,
                )
                reader.setScaledSize(scaled_sz)
        qimg = reader.read()
        if qimg.isNull():
            return None
        return qimg

    def run(self) -> None:
        if self._cancelled:
            return
        try:
            qimg = self._try_fast_qt_decode()
            if self._cancelled:
                return
            if qimg is None:
                pil_img = load_preview_image(
                    self.file_path,
                    max_edge=self.max_edge,
                    full_raw=self.full_raw,
                )
                if self._cancelled:
                    return
                rgb = pil_img.convert("RGB")
                raw_bytes = rgb.tobytes("raw", "RGB")
                qimg = QImage(
                    raw_bytes,
                    rgb.width,
                    rgb.height,
                    rgb.width * 3,
                    QImage.Format.Format_RGB888,
                ).copy()
            if not self._cancelled:
                self.image_loaded.emit(
                    self.request_id,
                    str(self.file_path),
                    qimg,
                    qimg.width(),
                    qimg.height(),
                    bool(self.full_raw),
                )
        except Exception as exc:
            if not self._cancelled:
                self.load_failed.emit(self.request_id, str(self.file_path), str(exc))


class BurstMetadataBackfillWorker(QThread):
    """Lightweight background worker that scans header-only EXIF/MakerNote burst tags
    for already-indexed photos so existing libraries immediately gain native camera burst stacking.
    """

    progress_changed = Signal(int, int)  # done, total
    backfill_finished = Signal(int, int)  # scanned_count, burst_tagged_count

    def __init__(self, db_path: Path, *, limit: int = 5000) -> None:
        super().__init__()
        self.db_path = db_path
        self.limit = limit
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        try:
            db = GalleryDatabase(self.db_path)
            pending = db.list_photos_needing_burst_backfill(limit=self.limit)
            total = len(pending)
            if total == 0:
                self.backfill_finished.emit(0, 0)
                return

            # Cache same-folder same-stem EXIF burst tags so paired JPG+RAW only parse once (2x faster)
            stem_cache: dict[tuple[str, str], tuple[int | None, str | None, int | None, str | None]] = {}
            buf: list[tuple[int | None, str | None, int | None, str | None, int]] = []
            scanned = 0
            found_burst = 0

            for idx, (pid, fpath) in enumerate(pending, start=1):
                if self._cancelled:
                    break
                p = Path(fpath)
                stem_key = (str(p.parent).lower(), p.stem.lower())
                if stem_key in stem_cache:
                    ms, bgid, seq, rel = stem_cache[stem_key]
                elif p.exists():
                    ms, bgid, seq, rel = extract_burst_exif(p)
                    if bgid or ms is not None or seq is not None or rel:
                        stem_cache[stem_key] = (ms, bgid, seq, rel)
                else:
                    ms, bgid, seq, rel = None, None, None, None

                if bgid or seq is not None:
                    found_burst += 1
                buf.append((ms, bgid, seq, rel, pid))
                scanned += 1

                if len(buf) >= 40:
                    db.batch_update_burst_metadata(buf)
                    buf.clear()
                    self.progress_changed.emit(idx, total)

            if buf:
                db.batch_update_burst_metadata(buf)
                buf.clear()

            if not self._cancelled:
                self.progress_changed.emit(scanned, total)
                self.backfill_finished.emit(scanned, found_burst)
        except Exception:
            if not self._cancelled:
                self.backfill_finished.emit(0, 0)


class DiskBurstMetaWorker(QThread):
    """Non-blocking header-only EXIF & MakerNote burst scanner for un-imported Disk Browser folders.

    Allows burst stacking to work immediately on fresh installations / un-imported directories
    without delaying the instant `os.scandir` folder listing.
    """

    progress_changed = Signal(int, int)  # done, total
    meta_ready = Signal(int, str, object)  # req_id, folder_path, dict[file_path, ExifMetadata]

    def __init__(self, req_id: int, folder_path: str, file_paths: list[str]) -> None:
        super().__init__()
        self.req_id = req_id
        self.folder_path = folder_path
        self.file_paths = list(file_paths)
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        try:
            total = len(self.file_paths)
            if total == 0:
                self.meta_ready.emit(self.req_id, self.folder_path, {})
                return

            results: dict[str, ExifMetadata] = {}
            max_workers = max(2, min(4, os.cpu_count() or 2))

            def _read_one(fpath: str) -> tuple[str, ExifMetadata]:
                if self._cancelled:
                    return fpath, ExifMetadata()
                p = Path(fpath)
                if not p.exists():
                    return fpath, ExifMetadata()
                return fpath, extract_exif(p, include_makernotes=True)

            done = 0
            with ThreadPoolExecutor(max_workers=max_workers) as pool:
                futs = [pool.submit(_read_one, fp) for fp in self.file_paths]
                for fut in as_completed(futs):
                    if self._cancelled:
                        break
                    try:
                        fpath, meta = fut.result()
                        results[fpath] = meta
                    except Exception:
                        pass
                    done += 1
                    if done % 25 == 0 or done == total:
                        self.progress_changed.emit(done, total)

            if not self._cancelled:
                self.meta_ready.emit(self.req_id, self.folder_path, results)
        except Exception:
            if not self._cancelled:
                self.meta_ready.emit(self.req_id, self.folder_path, {})
