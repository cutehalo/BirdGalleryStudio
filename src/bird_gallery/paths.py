"""Cross-platform application data & cache directory resolution (Windows portable / macOS Application Support / Linux)."""

from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path


def resolve_app_data_dir() -> Path:
    """Resolve writable directory for `bird_gallery.db` and `.bird_gallery_cache`.

    - Windows frozen `.exe`: next to `BirdGalleryStudio.exe` if writable (portable mode), else `%LOCALAPPDATA%/鸟羽集`.
    - macOS frozen `.app`: `~/Library/Application Support/BirdGalleryStudio` (never mutate inside signed `.app` bundle).
    - Linux frozen binary: `~/.local/share/BirdGalleryStudio`.
    - Source / dev mode: current working directory (with OS user-data fallback if read-only).
    """
    if getattr(sys, "frozen", False):
        if sys.platform == "darwin":
            mac_dir = Path.home() / "Library" / "Application Support" / "BirdGalleryStudio"
            mac_dir.mkdir(parents=True, exist_ok=True)
            return mac_dir

        if os.name == "nt":
            exe_dir = Path(sys.executable).resolve().parent
            probe = exe_dir / f".write_probe_{os.getpid()}_{uuid.uuid4().hex[:8]}.tmp"
            try:
                probe.write_bytes(b"ok")
                probe.unlink(missing_ok=True)
                return exe_dir
            except OSError:
                local_base = Path(os.environ.get("LOCALAPPDATA", str(Path.home())))
                legacy_fallback = local_base / "BirdGalleryStudio"
                fallback = legacy_fallback if legacy_fallback.exists() else (local_base / "鸟羽集")
                fallback.mkdir(parents=True, exist_ok=True)
                return fallback

        xdg_base = Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local" / "share")))
        linux_dir = xdg_base / "BirdGalleryStudio"
        linux_dir.mkdir(parents=True, exist_ok=True)
        return linux_dir

    cwd = Path.cwd()
    if sys.platform == "darwin" and str(cwd) == "/":
        mac_dir = Path.home() / "Library" / "Application Support" / "BirdGalleryStudio"
        mac_dir.mkdir(parents=True, exist_ok=True)
        return mac_dir
    return cwd


def relocate_thumbnail_path(
    thumbnail_path: str | Path | None,
    thumbnail_dir: str | Path | None = None,
) -> Path | None:
    """Resolve a stored thumbnail path, relocating moved `.bird_gallery_cache/thumbs/...` entries.

    When a portable installation folder (or `bird_gallery.db` + `.bird_gallery_cache`) is moved
    or upgraded from `--onefile` to `--onedir`, previously saved absolute `thumbnail_path` strings
    still point to the old parent directory. This helper transparently maps them into the active
    *thumbnail_dir* if the cached file exists there.
    """
    if not thumbnail_path:
        return None
    raw = str(thumbnail_path).strip()
    if not raw:
        return None

    direct = Path(raw)
    try:
        if direct.exists():
            return direct
    except OSError:
        pass

    active_thumbs = (
        Path(thumbnail_dir)
        if thumbnail_dir is not None
        else (resolve_app_data_dir() / ".bird_gallery_cache" / "thumbs")
    )

    # Split with both Windows and POSIX separators so cross-platform/moved paths work cleanly
    norm_parts = [part for part in raw.replace("\\", "/").split("/") if part]
    lower_parts = [part.lower() for part in norm_parts]

    candidates: list[Path] = []
    # Match ".../.bird_gallery_cache/thumbs/<subpath...>"
    for idx, part in enumerate(lower_parts):
        if part == ".bird_gallery_cache" and idx + 2 < len(norm_parts) and lower_parts[idx + 1] == "thumbs":
            rel = Path(*norm_parts[idx + 2 :])
            candidates.append(active_thumbs / rel)
            break

    # Fallback: match trailing ".../thumbs/<subpath...>" or direct filename inside active_thumbs
    if not candidates:
        for idx in range(len(lower_parts) - 1, -1, -1):
            if lower_parts[idx] == "thumbs" and idx + 1 < len(norm_parts):
                rel = Path(*norm_parts[idx + 1 :])
                candidates.append(active_thumbs / rel)
                break

    if norm_parts:
        fname = norm_parts[-1]
        candidates.append(active_thumbs / fname)
        candidates.append(active_thumbs / "_disk_preview" / fname)

    seen: set[str] = set()
    for cand in candidates:
        key = str(cand)
        if key in seen:
            continue
        seen.add(key)
        try:
            if cand.exists():
                return cand
        except OSError:
            continue

    return None


def resolve_best_preview_path(
    thumbnail_path: str | Path | None,
    file_path: str | Path | None,
    *,
    thumbnail_dir: str | Path | None = None,
) -> Path | None:
    """Return the fastest existing image path for previews/covers: relocated thumbnail -> original file."""
    relocated = relocate_thumbnail_path(thumbnail_path, thumbnail_dir=thumbnail_dir)
    if relocated is not None:
        return relocated

    if file_path:
        raw_fp = str(file_path).strip()
        if raw_fp:
            fp = Path(raw_fp)
            try:
                if fp.exists():
                    return fp
            except OSError:
                pass
    return None
