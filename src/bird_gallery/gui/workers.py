"""Background QThread workers with safe lifecycle management (never blocks the Qt GUI thread)."""

from __future__ import annotations

from dataclasses import replace
import hashlib
import os
import threading
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path

from PySide6.QtCore import QObject, QSize, QThread, Qt, Signal
from PySide6.QtGui import QImage, QImageReader

from bird_gallery.catalog import CatalogService
from bird_gallery.config import (
    ALL_SUPPORTED_EXTENSIONS,
    EngineConfig,
)
from bird_gallery.db import GalleryDatabase
from bird_gallery.image_io import extract_burst_exif, is_raw_file, load_preview_image, save_thumbnail
from bird_gallery.models import FilterQuery, PhotoRecord, ScanSummary
from bird_gallery.stacking import DEFAULT_BURST_GAP_MS, build_gallery_stacks
from bird_gallery.taxonomy import TaxonomyMapper


_DETACHED_THREADS: set[QThread] = set()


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
        try:
            worker.deleteLater()
        except RuntimeError:
            pass

    def cancel_all(self) -> None:
        for w in list(self._active):
            if hasattr(w, "cancel"):
                w.cancel()
            try:
                w.requestInterruption()
            except RuntimeError:
                pass

    def shutdown(self, timeout_ms: int = 1200) -> None:
        """Cancel, silence signals, wait briefly, and safely orphan any slow-blocking QThreads before dialog teardown."""
        workers = list(self._active)
        for w in workers:
            try:
                w.blockSignals(True)
                if hasattr(w, "cancel"):
                    w.cancel()
                w.requestInterruption()
            except RuntimeError:
                self._active.discard(w)
        for w in workers:
            try:
                if w.isRunning() and not w.wait(timeout_ms):
                    # Detach so GC never destroys a live QThread while a blocking socket finishes
                    w.setParent(None)
                    _DETACHED_THREADS.add(w)
                    w.finished.connect(lambda t=w: (_DETACHED_THREADS.discard(t), t.deleteLater()))
            except RuntimeError:
                pass
            self._active.discard(w)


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
        max_items: int = 20_000,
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


class LibraryGridLoadWorker(QThread):
    """Streams remaining SQLite photo pages off the UI thread so 50k-100k+ libraries open instantaneously.

    - When burst stacking is OFF: emits chunk_ready(req_id, chunk, is_done) for O(batch) incremental appends.
    - When burst stacking is ON: streams chunks for header progress, then computes build_gallery_stacks()
      off the UI thread and emits full_stacks_ready(req_id, all_raw, display_stacks, pair_cnt, burst_cnt).
    """

    total_count_ready = Signal(int, int)  # request_id, total_matching
    chunk_ready = Signal(int, object, bool)  # request_id, list[PhotoRecord], is_done
    progress_loaded = Signal(int, int)  # request_id, loaded_raw_count
    full_stacks_ready = Signal(int, object, object, int, int)  # req_id, raw_records, stacks, pair_cnt, burst_cnt
    load_failed = Signal(int, str)

    def __init__(
        self,
        request_id: int,
        db_path: Path,
        query: FilterQuery,
        *,
        start_offset: int,
        chunk_size: int = 4000,
        compute_stacks: bool = False,
        stack_bursts: bool = False,
        burst_gap_ms: int = DEFAULT_BURST_GAP_MS,
        expanded_stack_ids: set[str] | None = None,
        initial_records: list[PhotoRecord] | None = None,
    ) -> None:
        super().__init__()
        self.request_id = request_id
        self.db_path = db_path
        self.query = query
        self.start_offset = max(0, int(start_offset))
        self.chunk_size = max(500, int(chunk_size))
        self.compute_stacks = bool(compute_stacks)
        self.stack_bursts = bool(stack_bursts)
        self.burst_gap_ms = int(burst_gap_ms)
        self.expanded_stack_ids = set(expanded_stack_ids or ())
        self.initial_records = list(initial_records or ())
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        try:
            db = GalleryDatabase(self.db_path)
            if self._cancelled:
                return
            total_matching = db.count_photos(self.query)
            max_limit = max(0, int(self.query.limit))
            effective_total = min(total_matching, max_limit)
            if self._cancelled:
                return
            self.total_count_ready.emit(self.request_id, effective_total)

            all_records: list[PhotoRecord] = list(self.initial_records) if self.compute_stacks else []
            offset = self.start_offset
            loaded_so_far = self.start_offset

            while offset < max_limit and not self._cancelled:
                fetch_n = min(self.chunk_size, max_limit - offset)
                chunk_q = replace(self.query, limit=fetch_n, offset=offset)
                chunk = db.query_photos(chunk_q)
                if self._cancelled:
                    return
                if not chunk:
                    if not self.compute_stacks:
                        self.chunk_ready.emit(self.request_id, [], True)
                    break

                offset += len(chunk)
                loaded_so_far += len(chunk)
                is_done = (len(chunk) < fetch_n) or (offset >= max_limit) or (
                    effective_total > 0 and loaded_so_far >= effective_total
                )

                if self.compute_stacks:
                    all_records.extend(chunk)
                    self.progress_loaded.emit(self.request_id, loaded_so_far)
                else:
                    self.chunk_ready.emit(self.request_id, chunk, is_done)

                if is_done:
                    break

            if self._cancelled:
                return

            if self.compute_stacks:
                stacks, pair_cnt, burst_cnt = build_gallery_stacks(
                    all_records,
                    stack_jpg_raw=False,
                    stack_bursts=self.stack_bursts,
                    burst_gap_ms=self.burst_gap_ms,
                    expanded_stack_ids=self.expanded_stack_ids,
                )
                if not self._cancelled:
                    self.full_stacks_ready.emit(
                        self.request_id,
                        all_records,
                        stacks,
                        pair_cnt,
                        burst_cnt,
                    )
        except Exception as exc:
            if not self._cancelled:
                self.load_failed.emit(self.request_id, str(exc))


class ThumbnailStreamWorker(QThread):
    """Multi-core, viewport-windowed on-demand thumbnail decoder using fast QImageReader DCT scaling.

    1. When viewport_only=True (default for grids), decodes ONLY rows inside a padded window around
       the visible viewport ([start - pad_before, end + pad_after]) and sleeps at 0% CPU when caught up.
    2. Prevents offscreen decoding from thrashing the LRU cache or saturating SSD/CPU on 50k+ libraries.
    3. Supports live enqueue_tasks() for streamed grid pages and LRU-evicted cards scrolled back into view.
    """

    batch_ready = Signal(int, object)  # request_id, list[tuple[int, str, QImage]] -> (row_idx, thumb_path, qimg)
    rows_failed = Signal(int, object)  # request_id, list[str] file_paths that could not be decoded

    def __init__(
        self,
        request_id: int,
        tasks: list[tuple[int, str, str | None]],  # (row_idx, file_path, existing_thumb_path)
        box_size: int,
        disk_cache_dir: Path,
        batch_size: int = 8,
        priority_range: tuple[int, int] = (0, 36),
        *,
        viewport_only: bool = True,
        window_pad_before: int = 32,
        window_pad_after: int = 112,
        idle_exit_sec: float = 0.25,
    ) -> None:
        super().__init__()
        self.request_id = request_id
        self.tasks = list(tasks)
        self.box_size = box_size
        self.disk_cache_dir = disk_cache_dir
        self.batch_size = batch_size
        self.viewport_only = bool(viewport_only)
        self.window_pad_before = max(0, int(window_pad_before))
        self.window_pad_after = max(0, int(window_pad_after))
        self.idle_exit_sec = max(0.05, float(idle_exit_sec))
        self._cancelled = False
        self._accepting_tasks = True
        self._cond = threading.Condition()
        self._pending: dict[int, tuple[int, str, str | None]] = {t[0]: t for t in self.tasks}
        self._in_flight_rows: set[int] = set()
        self._failed_rows: set[int] = set()
        vis_s = max(0, int(priority_range[0]))
        vis_e = max(vis_s, int(priority_range[1]))
        self._vis_start = vis_s
        self._vis_end = vis_e
        self._prio_start = max(0, vis_s - self.window_pad_before)
        self._prio_end = vis_e + self.window_pad_after

    def set_priority_range(self, start_row: int, end_row: int) -> bool:
        with self._cond:
            if self._cancelled or not self._accepting_tasks:
                return False
            vis_s = max(0, int(start_row))
            vis_e = max(vis_s, int(end_row))
            self._vis_start = vis_s
            self._vis_end = vis_e
            self._prio_start = max(0, vis_s - self.window_pad_before)
            self._prio_end = vis_e + self.window_pad_after
            self._cond.notify_all()
            return True

    def enqueue_tasks(self, new_tasks: list[tuple[int, str, str | None]]) -> bool:
        """Thread-safely append new or LRU-evicted rows; returns False if the worker is shutting down."""
        if not new_tasks:
            with self._cond:
                return not self._cancelled and self._accepting_tasks
        added = False
        with self._cond:
            if self._cancelled or not self._accepting_tasks:
                return False
            for t in new_tasks:
                row = t[0]
                if row not in self._pending and row not in self._in_flight_rows and row not in self._failed_rows:
                    self._pending[row] = t
                    added = True
            if added:
                self._cond.notify_all()
            return True

    def cancel(self) -> None:
        with self._cond:
            self._cancelled = True
            self._accepting_tasks = False
            self._cond.notify_all()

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

    def _pop_next_task_locked(self) -> tuple[int, str, str | None] | None:
        if not self._pending:
            return None
        # 1. Strictly prioritize currently visible rows first
        for r in range(self._vis_start, self._vis_end + 1):
            t = self._pending.pop(r, None)
            if t is not None:
                self._in_flight_rows.add(r)
                return t
        # 2. Next, prefetch padded look-ahead below the viewport, then look-behind above
        for r in range(self._vis_end + 1, self._prio_end + 1):
            t = self._pending.pop(r, None)
            if t is not None:
                self._in_flight_rows.add(r)
                return t
        for r in range(self._vis_start - 1, self._prio_start - 1, -1):
            t = self._pending.pop(r, None)
            if t is not None:
                self._in_flight_rows.add(r)
                return t
        # 3. Viewport-only mode stops here (never decodes thousands of offscreen rows!)
        if self.viewport_only:
            return None
        first_key = next(iter(self._pending))
        t = self._pending.pop(first_key)
        self._in_flight_rows.add(first_key)
        return t

    def run(self) -> None:
        self.disk_cache_dir.mkdir(parents=True, exist_ok=True)
        with self._cond:
            if self._cancelled or not self._pending:
                self._accepting_tasks = False
                return

        max_workers = min(6, max(2, (os.cpu_count() or 4) // 2 + 1))
        batch: list[tuple[int, str, QImage]] = []

        try:
            with ThreadPoolExecutor(max_workers=max_workers) as pool:
                in_flight: dict = {}  # future -> (row_idx, file_path)
                max_in_flight = max_workers * 2

                def _refill() -> None:
                    with self._cond:
                        while len(in_flight) < max_in_flight and not self._cancelled:
                            nxt = self._pop_next_task_locked()
                            if nxt is None:
                                break
                            fut = pool.submit(self._decode_one, nxt)
                            in_flight[fut] = (nxt[0], nxt[1])

                while not self._cancelled:
                    _refill()
                    if not in_flight:
                        if batch and not self._cancelled:
                            self.batch_ready.emit(self.request_id, batch)
                            batch = []
                        with self._cond:
                            if self._cancelled:
                                self._accepting_tasks = False
                                break
                            # Brief warm-pool grace window for continuous scrolling, then exit cleanly (0 idle threads!)
                            prev_window = (self._vis_start, self._vis_end, len(self._pending))
                            self._cond.wait(timeout=self.idle_exit_sec)
                            if self._cancelled:
                                self._accepting_tasks = False
                                break
                            cur_window = (self._vis_start, self._vis_end, len(self._pending))
                            if cur_window == prev_window:
                                self._accepting_tasks = False
                                break
                        continue

                    done, _pending_futs = wait(list(in_flight.keys()), timeout=0.05, return_when=FIRST_COMPLETED)
                    if done:
                        finished_rows: list[int] = []
                        newly_failed_rows: list[int] = []
                        newly_failed_paths: list[str] = []
                        for fut in done:
                            meta = in_flight.pop(fut, None)
                            res = fut.result()
                            if meta is not None:
                                row_i, fpath = meta
                                finished_rows.append(row_i)
                                if res is None and not self._cancelled:
                                    newly_failed_rows.append(row_i)
                                    newly_failed_paths.append(fpath)
                            if res is not None:
                                batch.append(res)
                        if finished_rows:
                            with self._cond:
                                for row_i in finished_rows:
                                    self._in_flight_rows.discard(row_i)
                                for row_i in newly_failed_rows:
                                    self._failed_rows.add(row_i)
                        if newly_failed_paths and not self._cancelled:
                            self.rows_failed.emit(self.request_id, newly_failed_paths)
                    if len(batch) >= self.batch_size:
                        if self._cancelled:
                            return
                        self.batch_ready.emit(self.request_id, batch)
                        batch = []

            if batch and not self._cancelled:
                self.batch_ready.emit(self.request_id, batch)
        finally:
            with self._cond:
                self._accepting_tasks = False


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
                    # Do not permanently mark offline/unplugged-drive files as scanned
                    continue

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
