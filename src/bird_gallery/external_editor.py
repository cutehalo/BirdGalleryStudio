"""External Photo Editor Round-Trip (Photoshop / Lightroom / DxO / Capture One / Topaz)
and Automatic Edited-Version Derivative Sync with Full Metadata Inheritance.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bird_gallery.catalog import CatalogService
    from bird_gallery.db import GalleryDatabase
    from bird_gallery.models import PhotoRecord

EXTERNAL_EDITORS_SETTING_KEY = "external_editors_json"
AUTO_SYNC_EDITED_SETTING_KEY = "external_editor_auto_sync"

EDITED_OUTPUT_EXTS: frozenset[str] = frozenset({".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff"})
_EDIT_DELIMITERS: tuple[str, ...] = ("_", "-", ".", " ", "(")


@dataclass(slots=True)
class ExternalEditorConfig:
    """Configured external post-processing editor entry."""

    editor_id: str
    name: str
    executable_path: str
    is_default: bool = False

    def exists(self) -> bool:
        p = Path(self.executable_path)
        return p.exists() and (p.is_file() or (sys.platform == "darwin" and p.suffix.lower() == ".app"))


@dataclass(slots=True)
class EditedSyncMatch:
    """Result record for one newly synced edited derivative photo."""

    source_photo_id: int
    source_path: str
    edited_photo_id: int
    edited_path: str
    edited_name: str
    inherited_species: list[str]
    inherited_location: str
    inherited_tags_count: int
    inherited_albums_count: int
    editor_name: str = ""


def detect_installed_editors() -> list[ExternalEditorConfig]:
    """Fast filesystem scan for commonly installed photo editors on Windows or macOS."""
    found: list[ExternalEditorConfig] = []
    seen_paths: set[str] = set()

    def _register(eid: str, name: str, path: Path) -> None:
        norm = os.path.normcase(os.path.abspath(str(path)))
        if norm in seen_paths or not path.exists():
            return
        seen_paths.add(norm)
        found.append(ExternalEditorConfig(editor_id=eid, name=name, executable_path=str(path), is_default=(len(found) == 0)))

    if sys.platform.startswith("win"):
        pf = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
        pf86 = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
        local_app = Path(os.environ.get("LOCALAPPDATA", ""))

        # Adobe Photoshop (newest version first)
        adobe_dir = pf / "Adobe"
        if adobe_dir.is_dir():
            for d in sorted(adobe_dir.glob("Adobe Photoshop*"), reverse=True):
                exe = d / "Photoshop.exe"
                if exe.is_file():
                    _register("photoshop", "Adobe Photoshop", exe)
                    break
            lr = adobe_dir / "Adobe Lightroom Classic" / "Lightroom.exe"
            if lr.is_file():
                _register("lightroom_classic", "Adobe Lightroom Classic", lr)

        # DxO PureRAW & DxO PhotoLab
        dxo_dir = pf / "DxO"
        if dxo_dir.is_dir():
            for d in sorted(dxo_dir.glob("DxO PureRAW*"), reverse=True):
                for exe in sorted(d.glob("DxO PureRAW*.exe"), reverse=True):
                    _register("dxo_pureraw", d.name, exe)
                    break
            for d in sorted(dxo_dir.glob("DxO PhotoLab*"), reverse=True):
                exe = d / "DxO.PhotoLab.exe"
                if exe.is_file():
                    _register("dxo_photolab", d.name, exe)
                    break

        # Topaz Photo AI
        for base in (pf, pf86):
            topaz = base / "Topaz Labs LLC" / "Topaz Photo AI" / "Topaz Photo AI.exe"
            if topaz.is_file():
                _register("topaz_photo_ai", "Topaz Photo AI", topaz)
                break

        # Capture One
        c1_root = pf / "Capture One"
        if c1_root.is_dir():
            for d in sorted(c1_root.glob("Capture One*"), reverse=True):
                exe = d / "CaptureOne.exe"
                if exe.is_file():
                    _register("capture_one", "Capture One", exe)
                    break

        # Affinity Photo 2
        for cand in (
            pf / "Affinity" / "Photo 2" / "Photo.exe",
            local_app / "Programs" / "Affinity Photo 2" / "Photo.exe",
        ):
            if cand.is_file():
                _register("affinity_photo", "Affinity Photo", cand)
                break

        # Luminar Neo
        lum = pf / "Skylum" / "Luminar Neo" / "Luminar Neo.exe"
        if lum.is_file():
            _register("luminar_neo", "Luminar Neo", lum)

    elif sys.platform == "darwin":
        apps_dir = Path("/Applications")
        if apps_dir.is_dir():
            for pattern, eid, label in (
                ("Adobe Photoshop*/Adobe Photoshop*.app", "photoshop", "Adobe Photoshop"),
                ("Adobe Lightroom Classic/Adobe Lightroom Classic.app", "lightroom_classic", "Adobe Lightroom Classic"),
                ("DxO PureRAW*.app", "dxo_pureraw", "DxO PureRAW"),
                ("DxO PhotoLab*.app", "dxo_photolab", "DxO PhotoLab"),
                ("Topaz Photo AI.app", "topaz_photo_ai", "Topaz Photo AI"),
                ("Capture One*.app", "capture_one", "Capture One"),
                ("Affinity Photo*.app", "affinity_photo", "Affinity Photo"),
                ("Luminar Neo.app", "luminar_neo", "Luminar Neo"),
            ):
                for hit in sorted(apps_dir.glob(pattern), reverse=True):
                    _register(eid, label, hit)
                    break

    return found


def load_external_editors(db: "GalleryDatabase") -> list[ExternalEditorConfig]:
    """Load saved external editors from SQLite, seeding auto-detected ones on first run."""
    raw = (db.get_setting(EXTERNAL_EDITORS_SETTING_KEY, "") or "").strip()
    if not raw:
        detected = detect_installed_editors()
        if detected:
            save_external_editors(db, detected)
        return detected
    try:
        items = json.loads(raw)
        if not isinstance(items, list):
            return []
        out: list[ExternalEditorConfig] = []
        for it in items:
            if not isinstance(it, dict):
                continue
            name = str(it.get("name") or "").strip()
            exe = str(it.get("executable_path") or "").strip()
            if not name or not exe:
                continue
            eid = str(it.get("editor_id") or f"custom_{len(out)+1}").strip()
            out.append(
                ExternalEditorConfig(
                    editor_id=eid,
                    name=name,
                    executable_path=exe,
                    is_default=bool(it.get("is_default", False)),
                )
            )
        if out and not any(e.is_default for e in out):
            out[0].is_default = True
        return out
    except Exception:
        return []


def save_external_editors(db: "GalleryDatabase", editors: list[ExternalEditorConfig]) -> None:
    if editors and not any(e.is_default for e in editors):
        editors[0].is_default = True
    payload = [asdict(e) for e in editors]
    db.set_setting(EXTERNAL_EDITORS_SETTING_KEY, json.dumps(payload, ensure_ascii=False))


def get_default_external_editor(db: "GalleryDatabase") -> ExternalEditorConfig | None:
    editors = load_external_editors(db)
    for ed in editors:
        if ed.is_default and ed.exists():
            return ed
    for ed in editors:
        if ed.exists():
            return ed
    return editors[0] if editors else None


def launch_external_editor(editor: ExternalEditorConfig, file_paths: list[str | Path]) -> tuple[bool, str]:
    """Open *file_paths* in *editor* non-blockingly."""
    valid_paths = [str(Path(p)) for p in file_paths if p and Path(p).exists()]
    if not valid_paths:
        return False, "所选照片文件在磁盘上不存在，无法发送至外部后期软件。"
    if not editor.exists():
        return False, f"未找到外部软件程序：{editor.executable_path}\n请在「偏好设置 → 外部后期软件」中重新指定路径。"

    try:
        if sys.platform == "darwin" and editor.executable_path.lower().endswith(".app"):
            subprocess.Popen(["open", "-a", editor.executable_path, *valid_paths])
        else:
            subprocess.Popen([editor.executable_path, *valid_paths])
        return True, f"已在「{editor.name}」中打开 {len(valid_paths)} 张照片"
    except Exception as exc:
        return False, f"启动「{editor.name}」失败：{exc}"


def is_edited_derivative_candidate(source_path: str | Path, candidate_path: str | Path) -> bool:
    """Return True if *candidate_path* is a non-RAW edited derivative of *source_path* in the same folder."""
    src = Path(source_path)
    cand = Path(candidate_path)
    if cand.suffix.lower() not in EDITED_OUTPUT_EXTS:
        return False
    try:
        if os.path.normcase(os.path.abspath(str(src))) == os.path.normcase(os.path.abspath(str(cand))):
            return False
        if os.path.normcase(os.path.abspath(str(src.parent))) != os.path.normcase(os.path.abspath(str(cand.parent))):
            return False
    except OSError:
        return False

    src_stem = src.stem.lower()
    cand_stem = cand.stem.lower()
    if not src_stem or not cand_stem:
        return False
    # Exact same stem (e.g. DSC08702.ARW -> exported DSC08702.jpg)
    if cand_stem == src_stem:
        return True
    # Derived stem (e.g. DSC08702_DxO.jpg, DSC08702-Enhanced-NR.jpg, DSC08702_精修.jpg, DSC08702 (1).jpg)
    if cand_stem.startswith(src_stem) and len(cand_stem) > len(src_stem):
        return cand_stem[len(src_stem)] in _EDIT_DELIMITERS
    return False


def sync_edited_derivatives(
    catalog: "CatalogService",
    source_photos: list["PhotoRecord"],
    *,
    editor_name: str = "",
    known_preexisting_paths: set[str] | None = None,
) -> list[EditedSyncMatch]:
    """Scan folders of *source_photos* for newly exported edited derivatives and inherit all metadata.

    Inherited metadata includes:
    - All bird species (including multi-species co-occurrences)
    - Taken date (if editor stripped EXIF date)
    - Province / City / Birding spot & GPS
    - Feature tags (`photo_tags`)
    - Custom virtual albums (`album_photos`)
    - Rating & Pick flag (when newly imported edited version has none yet)
    """
    from PIL import Image, ImageOps
    from bird_gallery.image_io import extract_exif, save_thumbnail
    from bird_gallery.models import PhotoRecord

    db = catalog.db
    if not source_photos:
        return []

    edited_to_source, _source_to_edited = db.get_edited_version_maps()

    # Group valid indexed source photos by normalized parent folder
    by_folder: dict[str, list[PhotoRecord]] = {}
    for src in source_photos:
        if src is None or not src.file_path:
            continue
        p = Path(src.file_path)
        if not p.parent.is_dir():
            continue
        fk = os.path.normcase(os.path.abspath(str(p.parent)))
        by_folder.setdefault(fk, []).append(src)

    # Pre-index source records so longest matching stem wins when multiple sources share prefix
    preexisting_norm = {
        os.path.normcase(os.path.abspath(str(p))) for p in (known_preexisting_paths or set())
    }
    matches: list[EditedSyncMatch] = []

    for folder_norm, folder_sources in by_folder.items():
        folder_path = Path(folder_sources[0].file_path).parent
        # Sort sources so longest stem and RAW originals match first
        ordered_sources = sorted(
            folder_sources,
            key=lambda r: (len(Path(r.file_path).stem), 1 if r.is_raw else 0),
            reverse=True,
        )
        source_paths_norm = {
            os.path.normcase(os.path.abspath(str(r.file_path))) for r in ordered_sources
        }

        try:
            dir_files = [Path(e.path) for e in os.scandir(folder_path) if e.is_file()]
        except OSError:
            continue

        for cand in sorted(dir_files, key=lambda x: x.name.lower()):
            if cand.suffix.lower() not in EDITED_OUTPUT_EXTS:
                continue
            cand_norm = os.path.normcase(os.path.abspath(str(cand)))
            if cand_norm in source_paths_norm:
                continue
            # If a pre-launch snapshot was provided, skip ALL files that already existed before editing
            if cand_norm in preexisting_norm:
                continue
            existing_rec = db.get_photo_by_path(str(cand))
            if existing_rec is not None and existing_rec.photo_id in edited_to_source:
                continue

            matched_src: PhotoRecord | None = None
            for src in ordered_sources:
                if is_edited_derivative_candidate(src.file_path, cand):
                    matched_src = src
                    break
            if matched_src is None:
                continue

            # During manual scan (no pre-launch snapshot), do not falsely link camera-native RAW+JPG
            # sidecars (exact same stem, shot at the same timestamp with matching mtime) as edited outputs.
            if (
                known_preexisting_paths is None
                and matched_src.is_raw
                and cand.stem.lower() == Path(matched_src.file_path).stem.lower()
            ):
                try:
                    cand_mtime = cand.stat().st_mtime
                except OSError:
                    cand_mtime = 0.0
                src_mtime = float(matched_src.file_mtime or 0.0)
                if src_mtime > 0 and cand_mtime > 0 and abs(cand_mtime - src_mtime) <= 10.0:
                    cand_ta = (existing_rec.exif.taken_at if existing_rec is not None else None) or (
                        extract_exif(cand, include_makernotes=False).taken_at
                    )
                    if (
                        cand_ta
                        and matched_src.exif.taken_at
                        and cand_ta[:19] == matched_src.exif.taken_at[:19]
                    ):
                        continue

            # Ensure source photo itself is indexed and fetch freshest DB state
            src_ids = catalog.ensure_indexed([matched_src])
            if not src_ids:
                continue
            src_id = src_ids[0]
            fresh_src = db.get_photo(src_id, include_detections=False) or matched_src

            # Index candidate edited image into SQLite if not yet present
            if existing_rec is None:
                try:
                    stat = cand.stat()
                    thumb_path = None
                    with Image.open(cand) as _im:
                        oriented_im = ImageOps.exif_transpose(_im)
                        w, h = oriented_im.size
                        try:
                            thumb_dir = getattr(catalog, "thumbnail_dir", None) or catalog.config.thumbnail_dir
                            thumb_p = save_thumbnail(oriented_im.convert("RGB"), cand, thumb_dir, max_size=512)
                            if thumb_p is not None:
                                thumb_path = str(thumb_p)
                        except Exception:
                            thumb_path = None
                    exif = extract_exif(cand)
                    taken_date = (exif.taken_at or "")[:10] or fresh_src.taken_date
                    if not exif.taken_at and fresh_src.exif.taken_at:
                        exif.taken_at = fresh_src.exif.taken_at

                    new_rec = PhotoRecord(
                        file_path=str(cand),
                        folder_path=str(cand.parent),
                        file_name=cand.name,
                        file_ext=cand.suffix.lower(),
                        file_size=stat.st_size,
                        file_mtime=stat.st_mtime,
                        is_raw=False,
                        width=w,
                        height=h,
                        taken_date=taken_date,
                        location_province=fresh_src.location_province,
                        location_city=fresh_src.location_city,
                        location_name=fresh_src.location_name,
                        rating=fresh_src.rating,
                        pick_flag=fresh_src.pick_flag,
                        notes=fresh_src.notes,
                        exif=exif,
                        thumbnail_path=thumb_path,
                        burst_exif_scanned=True,
                    )
                    edited_id = db.upsert_photo(new_rec)
                except Exception:
                    continue
            else:
                if existing_rec.photo_id is None:
                    continue
                edited_id = existing_rec.photo_id

            # Atomically inherit species, date, location, tags, albums, rating & pick flag
            inh = db.inherit_photo_metadata(src_id, edited_id)

            # Link edited_photo_id -> source_photo_id in edited_versions table
            db.link_edited_version(edited_id, src_id, editor_name=editor_name)
            edited_to_source[edited_id] = src_id

            matches.append(
                EditedSyncMatch(
                    source_photo_id=src_id,
                    source_path=fresh_src.file_path,
                    edited_photo_id=edited_id,
                    edited_path=str(cand),
                    edited_name=cand.name,
                    inherited_species=list(inh.get("species") or []),
                    inherited_location=str(inh.get("location") or ""),
                    inherited_tags_count=int(inh.get("tags_count") or 0),
                    inherited_albums_count=int(inh.get("albums_count") or 0),
                    editor_name=editor_name,
                )
            )

    return matches
