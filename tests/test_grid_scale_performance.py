"""Tests for Grid scale ceiling upgrades: LRU caches, viewport-windowed thumbnails,
chunked SQL (>32,766 vars), search debounce, and progressive >5,000 photo loading.
"""

from __future__ import annotations

import os
from pathlib import Path
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtGui import QColor, QIcon, QImage, QPixmap
from PySide6.QtWidgets import QApplication

from bird_gallery.db import GalleryDatabase
from bird_gallery.gui.main_window import MainWindow
from bird_gallery.gui.workers import ThumbnailStreamWorker
from bird_gallery.models import FilterQuery


def _seed_many_photos(db: GalleryDatabase, count: int) -> None:
    now = "2026-10-15T10:00:00"
    rows = []
    for i in range(count):
        burst_grp = i // 10
        in_grp = i % 10
        bgid = f"B-{burst_grp:05d}" if in_grp < 3 else None
        bseq = (in_grp + 1) if in_grp < 3 else None
        rel = "Continuous High" if in_grp < 3 else "Single"
        # Space each photo by 5s (outside 1000ms burst gap), except 3-frame native bursts
        sec_total = (burst_grp * 60) + (in_grp * 5 if in_grp >= 3 else 0)
        hh = (8 + (sec_total // 3600)) % 24
        mm = (sec_total // 60) % 60
        ss = sec_total % 60
        rows.append(
            (
                f"D:\\MockBirds\\DSC{i:05d}.JPG",
                "D:\\MockBirds",
                f"DSC{i:05d}.JPG",
                ".jpg",
                120_000,
                1760000000.0 + i,
                0,
                1600,
                1200,
                f"2026-10-15T{hh:02d}:{mm:02d}:{ss:02d}",
                (in_grp * 150) if in_grp < 3 else 0,
                "2026-10-15",
                "SONY",
                "ILCE-1",
                bgid,
                bseq,
                rel,
                1,
                "白鹭" if (i % 5 == 0) else "大白鹭",
                "Egretta garzetta" if (i % 5 == 0) else "Ardea alba",
                now,
                now,
            )
        )
    with db.connect() as conn:
        conn.executemany(
            """
            INSERT INTO photos (
                file_path, folder_path, file_name, file_ext, file_size, file_mtime, is_raw,
                width, height, taken_at, taken_at_ms, taken_date,
                camera_make, camera_model, burst_group_id, burst_seq, release_mode,
                has_bird, primary_common_name_cn, primary_scientific_name, scanned_at, updated_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            rows,
        )


def test_chunked_sql_handles_over_35k_ids_and_lifted_filter_limit(tmp_path: Path) -> None:
    db = GalleryDatabase(tmp_path / "scale_sql.db")
    _seed_many_photos(db, 6200)

    # FilterQuery default limit no longer truncates at 5,000
    assert FilterQuery().limit >= 100_000
    assert db.count_photos(FilterQuery()) == 6200
    all_rows = db.query_photos(FilterQuery())
    assert len(all_rows) == 6200

    # Album membership / removal / manual stack chunking survive > 32,766 SQL variables
    alb = db.create_album("超大相册")
    db.add_photos_to_album(alb.album_id, [1, 2, 3, 2500, 6199])

    huge_ids = list(range(1, 35_001))
    counts = db.get_album_membership_counts(huge_ids)
    assert counts[alb.album_id] == 5

    removed = db.remove_photos_from_album(alb.album_id, huge_ids)
    assert removed == 5
    assert db.get_album_membership_counts(huge_ids) == {}

    updated_stack = db.set_manual_stack(huge_ids, "manual:test-big")
    assert updated_stack == 6200
    updated_cover = db.set_stack_cover([1, 2], huge_ids)
    assert updated_cover == 2


def test_viewport_windowed_thumbnail_worker_only_decodes_near_viewport(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    img_dir = tmp_path / "imgs"
    img_dir.mkdir()
    cache_dir = tmp_path / "cache"

    # Create 60 tiny valid JPEG files
    tasks: list[tuple[int, str, str | None]] = []
    for i in range(60):
        p = img_dir / f"bird_{i:03d}.jpg"
        Image.new("RGB", (64, 48), color=(30 + i * 2, 100, 140)).save(p, "JPEG")
        tasks.append((i, str(p), str(p)))

    decoded_rows: set[int] = set()
    worker = ThumbnailStreamWorker(
        request_id=1,
        tasks=tasks,
        box_size=96,
        disk_cache_dir=cache_dir,
        batch_size=4,
        priority_range=(0, 5),
        viewport_only=True,
        window_pad_before=2,
        window_pad_after=4,
        idle_exit_sec=0.6,
    )
    worker.batch_ready.connect(lambda _rid, batch: decoded_rows.update(r for r, _, _ in batch))
    worker.start()

    # Wait for initial viewport window [0..9] to finish
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline and not ({0, 1, 2, 3, 4, 5, 6, 7, 8, 9} <= decoded_rows):
        app.processEvents()
        time.sleep(0.02)
    # Give brief settle time (< idle_exit_sec) to verify offscreen rows 20..59 are NOT decoded eagerly
    time.sleep(0.15)
    app.processEvents()
    assert {0, 1, 2, 3, 4, 5} <= decoded_rows
    assert all(r <= 12 for r in decoded_rows), f"Unexpected eager offscreen decode: {sorted(decoded_rows)}"

    # Scroll far down to [45..50]: worker wakes up and decodes ONLY near 45..54
    worker.set_priority_range(45, 50)
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline and not ({45, 46, 47, 48, 49, 50} <= decoded_rows):
        app.processEvents()
        time.sleep(0.02)
    assert {45, 46, 47, 48, 49, 50} <= decoded_rows
    assert 25 not in decoded_rows

    # Simulate LRU eviction of row 0 followed by scroll back & enqueue_tasks
    decoded_rows.discard(0)
    worker.enqueue_tasks([tasks[0]])
    worker.set_priority_range(0, 3)
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline and (0 not in decoded_rows):
        app.processEvents()
        time.sleep(0.02)
    assert 0 in decoded_rows

    # Idle auto-exit cleanly releases worker thread without requiring manual cancel()
    assert worker.wait(2500)
    assert not worker.isRunning()


def test_mainwindow_lru_cache_debounce_and_over_5000_progressive_load(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    db_path = tmp_path / "gallery_big.db"
    db = GalleryDatabase(db_path)
    _seed_many_photos(db, 6200)
    # Start with burst stacking OFF to verify streaming chunk append
    db.set_setting("stack_burst_groups", "0")

    win = MainWindow(db_path=db_path, theme_already_applied=True)
    try:
        # 1. First page rendered synchronously immediately (1,000 items), background streams all 6,200
        assert len(win._current_photos) >= 1000
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline and (win._grid_is_streaming or len(win._current_photos) < 6200):
            app.processEvents()
            time.sleep(0.02)
        assert not win._grid_is_streaming
        assert len(win._current_photos) == 6200
        assert win.grid_list.count() == 6200
        assert win.filmstrip.count() == 6200
        assert len(win._photo_row_by_path) == 6200

        # 2. Verify true LRU eviction (oldest evicted first, hot keys preserved — never full-cleared)
        win._QIMAGE_CACHE_MAX = 5
        win._qimage_cache.clear()
        qi = QImage(16, 16, QImage.Format.Format_RGB32)
        qi.fill(QColor(10, 20, 30))
        for k in range(5):
            win._put_cached_qimage((f"p{k}", 96), qi)
        # Touch p0 so it becomes MRU; p1 is now LRU
        assert win._get_cached_qimage(("p0", 96)) is not None
        win._put_cached_qimage(("p5", 96), qi)
        assert len(win._qimage_cache) == 5
        assert ("p0", 96) in win._qimage_cache
        assert ("p1", 96) not in win._qimage_cache

        win._CARD_ICON_CACHE_MAX = 4
        win._card_icon_cache.clear()
        ic = QIcon(QPixmap.fromImage(qi))
        for k in range(4):
            win._put_cached_card_icon((f"c{k}",), ic)
        assert win._get_cached_card_icon(("c0",)) is not None
        win._put_cached_card_icon(("c4",), ic)
        assert len(win._card_icon_cache) == 4
        assert ("c0",) in win._card_icon_cache
        assert ("c1",) not in win._card_icon_cache

        # 3. Verify search debounce does NOT immediately wipe 6,200 rows on keystroke,
        #    and pressing Return triggers immediate reload
        win.search_box.setText("DSC00001")
        assert win._search_debounce_timer.isActive()
        assert len(win._current_photos) == 6200  # Not blocked synchronously on keystroke
        win._on_search_return_pressed()
        assert not win._search_debounce_timer.isActive()
        assert len(win._current_photos) == 1
        assert win._current_photos[0].file_name == "DSC00001.JPG"

        # 4. Reset search and toggle burst stacking ON -> off-thread stacking loads all 6,200 into bursts
        win.search_box.setText("")
        win._on_search_return_pressed()
        win.set_stack_bursts_enabled(True)
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline and win._grid_is_streaming:
            app.processEvents()
            time.sleep(0.02)
        assert not win._grid_is_streaming
        assert len(win._last_unfiltered_records) == 6200
        # Every 10 photos had 3 stacked into 1 burst -> 8 visible cards per 10 photos => 4,960 cards
        assert len(win._current_photos) == 4960
    finally:
        win.close()
        app.processEvents()
