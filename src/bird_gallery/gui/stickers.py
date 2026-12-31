"""Bird species sticker icon loader (uses bundled single-image sprite atlas `data/stickers_atlas_anime.webp`)."""

from __future__ import annotations

import json
import sys
import threading
from pathlib import Path

from PySide6.QtGui import QIcon, QImage, QPixmap

# Process-wide decoded atlas cache so the single sprite sheet is decoded only once in memory.
_ATLAS_QIMAGE_CACHE: dict[Path, QImage] = {}
_ATLAS_LOCK = threading.Lock()


def _candidate_data_dirs() -> list[Path]:
    dirs: list[Path] = []
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        dirs.append(exe_dir / "data")
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        dirs.append(Path(meipass) / "data")
    dirs.append(Path(__file__).resolve().parents[3] / "data")
    return dirs


def _candidate_live_sticker_dirs() -> list[Path]:
    """Candidate live `stickers` override directories beside the packaged executable."""
    dirs: list[Path] = []
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        dirs.append(exe_dir / "stickers")

    unique: list[Path] = []
    seen: set[str] = set()
    for d in dirs:
        key = str(d)
        if key not in seen and d.is_dir():
            seen.add(key)
            unique.append(d)
    return unique


def _pil_rgba_to_qimage(im) -> QImage:
    rgba = im.convert("RGBA")
    raw_bytes = rgba.tobytes("raw", "RGBA")
    return QImage(
        raw_bytes,
        rgba.width,
        rgba.height,
        rgba.width * 4,
        QImage.Format.Format_RGBA8888,
    ).copy()


def _pil_rgba_to_qicon(im, target_px: int = 56, crop_alpha: bool = False) -> QIcon:
    from PIL import Image

    rgba = im.convert("RGBA")
    if crop_alpha:
        bbox = rgba.getbbox()
        if bbox:
            rgba = rgba.crop(bbox)
    if rgba.width != target_px or rgba.height != target_px:
        canvas = Image.new("RGBA", (target_px, target_px), (0, 0, 0, 0))
        rgba.thumbnail((target_px - 2, target_px - 2), Image.Resampling.LANCZOS)
        ox = (target_px - rgba.width) // 2
        oy = (target_px - rgba.height) // 2
        canvas.paste(rgba, (ox, oy), rgba)
        rgba = canvas

    return QIcon(QPixmap.fromImage(_pil_rgba_to_qimage(rgba)))


def _load_atlas_qimage(atlas_path: Path) -> QImage | None:
    resolved = atlas_path.resolve()
    with _ATLAS_LOCK:
        cached = _ATLAS_QIMAGE_CACHE.get(resolved)
        if cached is not None and not cached.isNull():
            return cached
    # Try direct C++ QImage WebP decode first (avoids PIL RGBA copy), fallback to PIL
    qimg: QImage | None = None
    try:
        direct = QImage(str(resolved))
        if not direct.isNull():
            qimg = direct
    except Exception:
        qimg = None
    if qimg is None:
        try:
            from PIL import Image

            with Image.open(resolved) as im:
                qimg = _pil_rgba_to_qimage(im)
        except Exception:
            return None
    if qimg is not None and not qimg.isNull():
        with _ATLAS_LOCK:
            _ATLAS_QIMAGE_CACHE[resolved] = qimg
        return qimg
    return None


class StickerIconProvider:
    """Resolves species (common_name_cn / scientific_name) to small transparent bird sticker QIcons.

    Primary fast path crops 56x56 tiles directly from a single bundled WebP sprite sheet
    (`data/stickers_atlas_anime.webp`) held in RAM, eliminating thousands of small-file disk reads.
    """

    def __init__(self, extra_sticker_dir: str | Path | None = None) -> None:
        self._cache: dict[str, QIcon | None] = {}
        self._by_cn: dict[str, str] = {}
        self._by_sci: dict[str, str] = {}
        self._atlas_path: Path | None = None
        self._atlas_mtime: float = 0.0
        self._atlas_cell_size: int = 56
        self._atlas_cols: int = 0
        self._atlas_slots: dict[str, int] = {}
        self._mini_dirs: list[Path] = []
        self._live_dirs: list[Path] = []

        if extra_sticker_dir is not None and Path(extra_sticker_dir).is_dir():
            self._live_dirs.append(Path(extra_sticker_dir))
        self._live_dirs.extend(_candidate_live_sticker_dirs())

        for d in _candidate_data_dirs():
            mini = d / "mini_stickers"
            if mini.is_dir():
                self._mini_dirs.append(mini)
            alias_file = d / "sticker_aliases.json"
            if alias_file.is_file() and not self._by_cn:
                try:
                    payload = json.loads(alias_file.read_text(encoding="utf-8"))
                    self._by_cn = dict(payload.get("by_cn") or {})
                    self._by_sci = dict(payload.get("by_sci") or {})
                    atlas_meta = payload.get("atlas")
                    if isinstance(atlas_meta, dict):
                        atlas_filename = str(atlas_meta.get("file") or "stickers_atlas_anime.webp")
                        cand_atlas = d / atlas_filename
                        if cand_atlas.is_file():
                            self._atlas_path = cand_atlas
                            try:
                                self._atlas_mtime = cand_atlas.stat().st_mtime
                            except OSError:
                                self._atlas_mtime = 0.0
                            self._atlas_cell_size = max(1, int(atlas_meta.get("cell_size") or 56))
                            self._atlas_cols = max(1, int(atlas_meta.get("cols") or 1))
                            raw_slots = atlas_meta.get("slots") or {}
                            if isinstance(raw_slots, dict):
                                self._atlas_slots = {str(k): int(v) for k, v in raw_slots.items()}
                except Exception:
                    pass

    @property
    def atlas_path(self) -> Path | None:
        return self._atlas_path

    def is_atlas_cached(self) -> bool:
        if self._atlas_path is None:
            return True
        resolved = self._atlas_path.resolve()
        with _ATLAS_LOCK:
            cached = _ATLAS_QIMAGE_CACHE.get(resolved)
            return cached is not None and not cached.isNull()

    def prewarm_atlas(self) -> bool:
        """Thread-safe background pre-decode of the WebP sprite atlas into RAM."""
        if self._atlas_path is None:
            return False
        return _load_atlas_qimage(self._atlas_path) is not None

    def has_bundled_stem(self, stem: str) -> bool:
        """Return True if *stem* is present in the bundled sprite atlas or legacy mini_stickers."""
        if stem in self._atlas_slots and self._atlas_path is not None:
            return True
        return any((mdir / f"{stem}.webp").is_file() for mdir in self._mini_dirs)

    def get_species_icon(self, species_cn: str, scientific_name: str = "") -> QIcon | None:
        """Return QIcon for a bird species if a sticker exists, else None (caller uses fallback 🐦)."""
        cache_key = f"{species_cn}|{scientific_name}"
        if cache_key in self._cache:
            return self._cache[cache_key]

        stems = self._candidate_stems(species_cn, scientific_name)
        icon = self._load_first_matching_icon(stems)
        self._cache[cache_key] = icon
        return icon

    def _candidate_stems(self, species_cn: str, scientific_name: str) -> list[str]:
        stems: list[str] = []
        cn = species_cn.strip()
        sci = scientific_name.strip()

        if cn and cn in self._by_cn:
            stems.append(self._by_cn[cn])
        if sci:
            sci_low = sci.lower()
            if sci_low in self._by_sci:
                stems.append(self._by_sci[sci_low])
            stems.append(sci.replace(" ", "_"))
        # Runtime fallback via Zheng4 / BirdReport synonym table (e.g. old Latin genus or CN variant)
        from bird_gallery.taxonomy import BIRDREPORT_SYNONYM_TO_SCI

        for probe in (cn, sci.lower() if sci else ""):
            if probe and probe in BIRDREPORT_SYNONYM_TO_SCI:
                mapped_sci = BIRDREPORT_SYNONYM_TO_SCI[probe].lower()
                if mapped_sci in self._by_sci:
                    stems.append(self._by_sci[mapped_sci])
        if cn:
            stems.append(cn)

        # Deduplicate preserving order
        out: list[str] = []
        seen: set[str] = set()
        for s in stems:
            if s and s not in seen:
                seen.add(s)
                out.append(s)
        return out

    def _crop_from_atlas(self, stem: str) -> QIcon | None:
        if self._atlas_path is None or self._atlas_cols <= 0:
            return None
        slot_idx = self._atlas_slots.get(stem)
        if slot_idx is None:
            return None
        atlas_qimg = _load_atlas_qimage(self._atlas_path)
        if atlas_qimg is None:
            return None
        cell = self._atlas_cell_size
        x = (slot_idx % self._atlas_cols) * cell
        y = (slot_idx // self._atlas_cols) * cell
        if x + cell > atlas_qimg.width() or y + cell > atlas_qimg.height():
            return None
        tile = atlas_qimg.copy(x, y, cell, cell)
        if tile.isNull():
            return None
        return QIcon(QPixmap.fromImage(tile))

    def _load_first_matching_icon(self, stems: list[str]) -> QIcon | None:
        for stem in stems:
            # Check if a live user-override sticker exists beside the app
            live_file: Path | None = None
            for ldir in self._live_dirs:
                for ext in (".webp", ".png"):
                    cand = ldir / f"{stem}{ext}"
                    if cand.is_file():
                        live_file = cand
                        break
                if live_file is not None:
                    break

            # Primary O(1) RAM fast path: single sprite sheet atlas
            if stem in self._atlas_slots and self._atlas_path is not None:
                use_live = False
                if live_file is not None:
                    try:
                        if live_file.stat().st_mtime > self._atlas_mtime + 1.0:
                            use_live = True
                    except OSError:
                        pass
                if not use_live:
                    icon = self._crop_from_atlas(stem)
                    if icon is not None:
                        return icon

            # Legacy fallback: individual mini_stickers directory (if present)
            from PIL import Image

            for mdir in self._mini_dirs:
                mcand = mdir / f"{stem}.webp"
                if mcand.is_file():
                    if live_file is not None:
                        try:
                            if live_file.stat().st_mtime > mcand.stat().st_mtime + 1.0:
                                break
                        except OSError:
                            pass
                    try:
                        with Image.open(mcand) as im:
                            return _pil_rgba_to_qicon(im, target_px=56, crop_alpha=False)
                    except Exception:
                        continue

            if live_file is not None:
                try:
                    with Image.open(live_file) as im:
                        return _pil_rgba_to_qicon(im, target_px=56, crop_alpha=True)
                except Exception:
                    continue

        return None
