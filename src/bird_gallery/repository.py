"""Configurable Photo Repository Manager: composable folder levels, move/copy ingest, and lossless undo."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import shutil
from typing import Literal

from bird_gallery.config import ALL_SUPPORTED_EXTENSIONS
from bird_gallery.db import GalleryDatabase
from bird_gallery.exporter import sanitize_folder_segment
from bird_gallery.models import PhotoRecord
from bird_gallery.taxonomy import TaxonomyMapper

REPOSITORY_CONFIG_SETTING_KEY = "photo_repository_config_v1"

IngestMode = Literal["move", "copy"]

# Common photo editing / metadata sidecar file extensions moved/copied alongside matching photos
SIDECAR_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".xmp",   # Adobe Camera Raw / Lightroom / Darktable / Bridge
        ".acr",   # Adobe Camera Raw AI Denoise / Masking / Lens Blur
        ".dop",   # DxO PhotoLab / PureRAW
        ".pp3",   # RawTherapee
        ".on1",   # ON1 Photo RAW
        ".cos",   # Capture One
        ".nksc",  # Nikon NX Studio
        ".dr4",   # Canon DPP4
        ".arp",   # ART
        ".pto",   # Hugin panorama
        ".thm",   # Camera thumbnail sidecar
    }
)


@dataclass(frozen=True, slots=True)
class RepoTokenSpec:
    key: str
    label: str
    sample: str
    group: str  # "taxonomy" | "time" | "location" | "meta"


REPO_TOKENS: tuple[RepoTokenSpec, ...] = (
    RepoTokenSpec("order_cn", "目", "佛法僧目", "taxonomy"),
    RepoTokenSpec("family_cn", "科", "翠鸟科", "taxonomy"),
    RepoTokenSpec("species_cn", "鸟种", "普通翠鸟", "taxonomy"),
    RepoTokenSpec("scientific_name", "拉丁学名", "Alcedo atthis", "taxonomy"),
    RepoTokenSpec("year", "年份", "2026", "time"),
    RepoTokenSpec("year_month", "年月", "2026-11", "time"),
    RepoTokenSpec("date", "日期", "2026-11-15", "time"),
    RepoTokenSpec("province", "省份", "北京", "location"),
    RepoTokenSpec("city", "地市", "朝阳区", "location"),
    RepoTokenSpec("location", "观鸟点", "奥森北园", "location"),
    RepoTokenSpec("primary_tag", "特征标签", "飞版", "meta"),
)

REPO_TOKEN_MAP: dict[str, RepoTokenSpec] = {t.key: t for t in REPO_TOKENS}

REPO_PRESETS: tuple[tuple[str, list[list[str]]], ...] = (
    ("目 / 科 / 鸟种", [["order_cn"], ["family_cn"], ["species_cn"]]),
    ("仅鸟种（单层）", [["species_cn"]]),
    ("鸟种 / 日期_观鸟点", [["species_cn"], ["date", "location"]]),
    ("年份 / 日期_观鸟点 / 鸟种", [["year"], ["date", "location"], ["species_cn"]]),
    ("目 / 科 / 鸟种 / 日期_观鸟点", [["order_cn"], ["family_cn"], ["species_cn"], ["date", "location"]]),
    ("省份 / 观鸟点 / 鸟种", [["province"], ["location"], ["species_cn"]]),
)


@dataclass(slots=True)
class RepositoryConfig:
    """User-configured photo archive repository root and composable multi-level folder structure."""

    root_dir: str = ""
    levels: list[list[str]] = field(
        default_factory=lambda: [["order_cn"], ["family_cn"], ["species_cn"]]
    )
    separator: str = "_"
    default_mode: IngestMode = "move"
    skip_unclassified: bool = True

    @property
    def is_configured(self) -> bool:
        return bool(self.root_dir and self.root_dir.strip() and self.normalized_levels())

    @property
    def uses_taxonomy_tokens(self) -> bool:
        tax_keys = {"order_cn", "family_cn", "species_cn", "scientific_name"}
        return any(tok in tax_keys for lvl in self.normalized_levels() for tok in lvl)

    def normalized_levels(self) -> list[list[str]]:
        out: list[list[str]] = []
        for lvl in self.levels:
            clean = [k for k in lvl if k in REPO_TOKEN_MAP]
            if clean:
                out.append(clean)
        return out or [["species_cn"]]

    def format_template_summary(self) -> str:
        sep = self.separator if self.separator else "_"
        parts = [sep.join(REPO_TOKEN_MAP[k].label for k in lvl) for lvl in self.normalized_levels()]
        return " / ".join(parts)

    def preview_sample_path(self, filename: str = "DSC05693.JPG") -> str:
        root = self.root_dir.strip() or r"D:\鸟羽集仓库"
        sep = self.separator if self.separator else "_"
        segs = [sep.join(REPO_TOKEN_MAP[k].sample for k in lvl) for lvl in self.normalized_levels()]
        return str(Path(root) / Path(*segs) / filename)

    def to_json(self) -> str:
        return json.dumps(
            {
                "root_dir": self.root_dir.strip(),
                "levels": self.normalized_levels(),
                "separator": self.separator,
                "default_mode": self.default_mode if self.default_mode in ("move", "copy") else "move",
                "skip_unclassified": bool(self.skip_unclassified),
            },
            ensure_ascii=False,
        )

    @classmethod
    def from_json(cls, raw: str) -> "RepositoryConfig":
        if not raw or not raw.strip():
            return cls()
        try:
            data = json.loads(raw)
        except Exception:
            return cls()
        if not isinstance(data, dict):
            return cls()
        raw_levels = data.get("levels")
        levels: list[list[str]] = []
        if isinstance(raw_levels, list):
            for lvl in raw_levels:
                if isinstance(lvl, list):
                    valid = [str(k) for k in lvl if str(k) in REPO_TOKEN_MAP]
                    if valid:
                        levels.append(valid)
        mode_raw = str(data.get("default_mode") or "move").lower()
        mode: IngestMode = "copy" if mode_raw == "copy" else "move"
        sep = str(data.get("separator", "_"))
        if sep not in ("_", "-", "·", " "):
            sep = "_"
        return cls(
            root_dir=str(data.get("root_dir") or "").strip(),
            levels=levels or [["order_cn"], ["family_cn"], ["species_cn"]],
            separator=sep,
            default_mode=mode,
            skip_unclassified=bool(data.get("skip_unclassified", True)),
        )


@dataclass(slots=True)
class RepositoryPlanItem:
    photo: PhotoRecord
    source_path: Path
    target_path: Path
    relative_folder: str
    status: str  # "planned" | "already_in_repo" | "skipped_unclassified" | "missing_source" | "same_path"
    reason: str = ""
    sidecars: list[tuple[Path, Path]] = field(default_factory=list)  # [(src_sidecar, dst_sidecar), ...]


@dataclass(slots=True)
class RepositoryPlan:
    config: RepositoryConfig
    mode: IngestMode
    items: list[RepositoryPlanItem] = field(default_factory=list)

    @property
    def planned_items(self) -> list[RepositoryPlanItem]:
        return [it for it in self.items if it.status == "planned"]

    @property
    def planned_sidecar_count(self) -> int:
        return sum(len(it.sidecars) for it in self.planned_items)

    @property
    def skipped_in_repo_count(self) -> int:
        return sum(1 for it in self.items if it.status in ("already_in_repo", "same_path"))

    @property
    def skipped_unclassified_count(self) -> int:
        return sum(1 for it in self.items if it.status == "skipped_unclassified")

    @property
    def missing_count(self) -> int:
        return sum(1 for it in self.items if it.status == "missing_source")


@dataclass(slots=True)
class RepositoryExecutionReport:
    batch_id: int | None
    mode: IngestMode
    succeeded: int = 0
    skipped: int = 0
    failed: int = 0
    sidecar_succeeded: int = 0
    sidecar_failed: int = 0
    errors: list[tuple[str, str]] = field(default_factory=list)
    moved_paths: dict[str, str] = field(default_factory=dict)  # old_path -> new_path


@dataclass(slots=True)
class RepositoryUndoReport:
    batch_id: int
    mode: str
    restored: int = 0
    sidecar_restored: int = 0
    failed: int = 0
    errors: list[tuple[str, str]] = field(default_factory=list)


def find_matching_sidecars(
    src_photo: Path,
    dir_entries: list[Path] | None = None,
) -> list[tuple[Path, str]]:
    """Find same-folder sidecar files (.acr, .xmp, .dop, etc.) belonging to *src_photo*.

    Supports both same-stem sidecars (`DSC04242.acr`, `DSC04242.xmp`) -> kind `"stem"`,
    and full-filename sidecars (`DSC04242.ARW.xmp`, `DSC04242.ARW.dop`) -> kind `"full"`.
    """
    parent = src_photo.parent
    if dir_entries is None:
        if not parent.is_dir():
            return []
        try:
            dir_entries = [Path(e.path) for e in os.scandir(parent) if e.is_file()]
        except OSError:
            return []

    photo_stem_low = src_photo.stem.lower()
    photo_name_low = src_photo.name.lower()
    matches: list[tuple[Path, str]] = []
    for entry in dir_entries:
        ext_low = entry.suffix.lower()
        if not ext_low or ext_low not in SIDECAR_EXTENSIONS or ext_low in ALL_SUPPORTED_EXTENSIONS:
            continue
        name_low = entry.name.lower()
        if name_low == photo_name_low:
            continue
        if entry.stem.lower() == photo_stem_low:
            matches.append((entry, "stem"))
        elif name_low == f"{photo_name_low}{ext_low}":
            matches.append((entry, "full"))
    matches.sort(key=lambda x: x[0].name.lower())
    return matches


def is_path_inside_dir(path: str | Path, root_dir: str | Path) -> bool:
    """Case-aware (Windows-safe) check whether *path* is located inside *root_dir*."""
    if not str(root_dir).strip():
        return False
    try:
        p_norm = os.path.normcase(os.path.abspath(str(Path(path).expanduser())))
        r_norm = os.path.normcase(os.path.abspath(str(Path(root_dir).expanduser())))
        return os.path.commonpath([p_norm, r_norm]) == r_norm
    except (ValueError, OSError):
        return False


def _cleanup_empty_parents(start_dir: Path, stop_root: Path) -> None:
    """Remove empty leaf directories upwards until reaching *stop_root* (never deletes *stop_root*)."""
    try:
        stop_norm = os.path.normcase(os.path.abspath(str(stop_root)))
    except OSError:
        return
    cur = start_dir
    while True:
        try:
            cur_norm = os.path.normcase(os.path.abspath(str(cur)))
        except OSError:
            break
        if cur_norm == stop_norm or not is_path_inside_dir(cur, stop_root):
            break
        try:
            if cur.exists() and cur.is_dir() and not any(cur.iterdir()):
                cur.rmdir()
                cur = cur.parent
            else:
                break
        except OSError:
            break


class PhotoRepositoryService:
    """Service managing repository configuration, folder-level resolution, move/copy ingest, and undo."""

    def __init__(
        self,
        db: GalleryDatabase,
        taxonomy: TaxonomyMapper | None = None,
    ) -> None:
        self.db = db
        self.taxonomy = taxonomy or TaxonomyMapper()

    def load_config(self) -> RepositoryConfig:
        raw = self.db.get_setting(REPOSITORY_CONFIG_SETTING_KEY, "")
        return RepositoryConfig.from_json(raw)

    def save_config(self, config: RepositoryConfig) -> RepositoryConfig:
        self.db.set_setting(REPOSITORY_CONFIG_SETTING_KEY, config.to_json())
        if config.root_dir.strip() and Path(config.root_dir.strip()).is_dir():
            self.db.add_watched_folder(config.root_dir.strip())
        return config

    def resolve_token_values(self, photo: PhotoRecord) -> dict[str, str]:
        """Resolve all supported folder-level token values for *photo*."""
        species_cn = photo.effective_common_name_cn if photo.has_assigned_species else "未知鸟种"
        sci_name = photo.effective_scientific_name or ""
        order_cn = photo.primary_order_cn or ""
        family_cn = photo.primary_family_cn or ""

        if (not order_cn or not family_cn or not sci_name) and photo.has_assigned_species:
            entry = self.taxonomy.lookup_by_cn(species_cn) or (
                self.taxonomy.lookup(sci_name) if sci_name else None
            )
            if entry is not None:
                order_cn = order_cn or entry.order_cn
                family_cn = family_cn or entry.family_cn
                sci_name = sci_name or entry.scientific_name

        eff_date = photo.manual_date or photo.taken_date or ""
        if not eff_date and photo.exif.taken_at and len(photo.exif.taken_at) >= 10:
            eff_date = photo.exif.taken_at[:10]
        year_val = eff_date[:4] if len(eff_date) >= 4 else "未知年份"
        ym_val = eff_date[:7] if len(eff_date) >= 7 else "未知年月"
        date_val = eff_date[:10] if len(eff_date) >= 10 else "未知日期"

        prov_val = photo.location_province.strip() or "未知省份"
        city_val = photo.location_city.strip() or "未知地市"
        loc_val = photo.location_name.strip() or photo.display_location or "未知地点"
        tag_val = photo.tags[0] if photo.tags else "未贴标签"
        rating_val = f"{photo.rating}星" if photo.rating > 0 else "未评级"

        return {
            "order_cn": sanitize_folder_segment(order_cn, "未知目"),
            "family_cn": sanitize_folder_segment(family_cn, "未知科"),
            "species_cn": sanitize_folder_segment(species_cn, "未知鸟种"),
            "scientific_name": sanitize_folder_segment(sci_name, "Unknown"),
            "year": sanitize_folder_segment(year_val, "未知年份"),
            "year_month": sanitize_folder_segment(ym_val, "未知年月"),
            "date": sanitize_folder_segment(date_val, "未知日期"),
            "province": sanitize_folder_segment(prov_val, "未知省份"),
            "city": sanitize_folder_segment(city_val, "未知地市"),
            "location": sanitize_folder_segment(loc_val, "未知地点"),
            "primary_tag": sanitize_folder_segment(tag_val, "未贴标签"),
            "rating": sanitize_folder_segment(rating_val, "未评级"),
        }

    def build_relative_folder(self, photo: PhotoRecord, config: RepositoryConfig) -> Path:
        """Render the custom composable multi-level relative directory path for *photo*."""
        values = self.resolve_token_values(photo)
        sep = config.separator if config.separator else "_"
        segments: list[str] = []
        for lvl in config.normalized_levels():
            combined = sep.join(values[k] for k in lvl if k in values)
            seg = sanitize_folder_segment(combined, "未分类")
            segments.append(seg)
        return Path(*segments) if segments else Path(values["species_cn"])

    def plan_ingest(
        self,
        photos: list[PhotoRecord],
        config: RepositoryConfig,
        *,
        mode: IngestMode | None = None,
        include_in_repo: bool = False,
    ) -> RepositoryPlan:
        """Build a dry-run ingest plan preserving JPG+RAW stem pairing on filename collisions."""
        eff_mode: IngestMode = mode or config.default_mode
        plan = RepositoryPlan(config=config, mode=eff_mode)
        if not config.root_dir.strip():
            return plan

        root = Path(config.root_dir.strip()).expanduser().resolve()
        # Cache source folder file listings once per parent directory for fast O(1) sidecar lookup
        dir_entries_cache: dict[str, list[Path]] = {}

        def _get_dir_entries(parent: Path) -> list[Path]:
            p_key = os.path.normcase(str(parent))
            cached = dir_entries_cache.get(p_key)
            if cached is not None:
                return cached
            entries: list[Path] = []
            if parent.is_dir():
                try:
                    entries = [Path(e.path) for e in os.scandir(parent) if e.is_file()]
                except OSError:
                    entries = []
            dir_entries_cache[p_key] = entries
            return entries

        # Pre-collect all suffixes (including same-stem sidecars) per (src_parent, stem, target_dir)
        # so JPG+RAW pairs and their .acr/.xmp sidecars collide-check jointly
        pair_suffixes: dict[tuple[str, str, str], set[str]] = {}
        for photo in photos:
            src_p = Path(photo.file_path)
            rel_p = self.build_relative_folder(photo, config)
            pk = (
                os.path.normcase(str(src_p.parent)),
                src_p.stem.lower(),
                os.path.normcase(str(root / rel_p)),
            )
            exts = pair_suffixes.setdefault(pk, set())
            exts.add(src_p.suffix)
            for sc_path, sc_kind in find_matching_sidecars(src_p, _get_dir_entries(src_p.parent)):
                if sc_kind == "stem":
                    exts.add(sc_path.suffix)
                else:
                    exts.add(f"{src_p.suffix}{sc_path.suffix}")

        # Preserve paired JPG+RAW+sidecar stem numbering when resolving target filename collisions
        stem_suffix_map: dict[tuple[str, str, str], str] = {}
        reserved: set[str] = set()
        planned_sidecar_sources: set[str] = set()

        for photo in photos:
            src = Path(photo.file_path)
            rel_dir = self.build_relative_folder(photo, config)
            target_dir = root / rel_dir
            desired = target_dir / src.name

            if not src.exists():
                plan.items.append(
                    RepositoryPlanItem(
                        photo=photo,
                        source_path=src,
                        target_path=desired,
                        relative_folder=str(rel_dir),
                        status="missing_source",
                        reason="原文件不存在",
                    )
                )
                continue

            if config.skip_unclassified and config.uses_taxonomy_tokens and not photo.has_assigned_species:
                plan.items.append(
                    RepositoryPlanItem(
                        photo=photo,
                        source_path=src,
                        target_path=desired,
                        relative_folder=str(rel_dir),
                        status="skipped_unclassified",
                        reason="尚未归类鸟种",
                    )
                )
                continue

            in_repo = is_path_inside_dir(src, root)
            if in_repo and not include_in_repo:
                plan.items.append(
                    RepositoryPlanItem(
                        photo=photo,
                        source_path=src,
                        target_path=desired,
                        relative_folder=str(rel_dir),
                        status="already_in_repo",
                        reason="已在仓库目录内",
                    )
                )
                continue

            try:
                if os.path.normcase(os.path.abspath(str(desired))) == os.path.normcase(os.path.abspath(str(src))):
                    plan.items.append(
                        RepositoryPlanItem(
                            photo=photo,
                            source_path=src,
                            target_path=desired,
                            relative_folder=str(rel_dir),
                            status="same_path",
                            reason="已在目标位置",
                        )
                    )
                    continue
            except OSError:
                pass

            # Resolve filename collision keeping same-folder same-stem JPG+RAW paired together
            pair_key = (
                os.path.normcase(str(src.parent)),
                src.stem.lower(),
                os.path.normcase(str(target_dir)),
            )
            if pair_key in stem_suffix_map:
                chosen_stem = stem_suffix_map[pair_key]
                candidate = target_dir / f"{chosen_stem}{src.suffix}"
            else:
                group_exts = pair_suffixes.get(pair_key) or {src.suffix}
                chosen_stem = src.stem
                counter = 1
                while any(
                    (target_dir / f"{chosen_stem}{ext}").exists()
                    or os.path.normcase(str(target_dir / f"{chosen_stem}{ext}")) in reserved
                    for ext in group_exts
                ):
                    chosen_stem = f"{src.stem}_{counter}"
                    counter += 1
                stem_suffix_map[pair_key] = chosen_stem
                candidate = target_dir / f"{chosen_stem}{src.suffix}"

            reserved.add(os.path.normcase(str(candidate)))

            # Collect matching sidecars (.acr, .xmp, .dop, etc.) in the same folder, deduplicated across pairs
            item_sidecars: list[tuple[Path, Path]] = []
            for sc_src, sc_kind in find_matching_sidecars(src, _get_dir_entries(src.parent)):
                sc_norm = os.path.normcase(os.path.abspath(str(sc_src)))
                if sc_norm in planned_sidecar_sources:
                    continue
                if sc_kind == "stem":
                    sc_dst = target_dir / f"{candidate.stem}{sc_src.suffix}"
                else:
                    sc_dst = target_dir / f"{candidate.name}{sc_src.suffix}"
                try:
                    if os.path.normcase(os.path.abspath(str(sc_dst))) == sc_norm:
                        continue
                except OSError:
                    pass
                planned_sidecar_sources.add(sc_norm)
                reserved.add(os.path.normcase(str(sc_dst)))
                item_sidecars.append((sc_src, sc_dst))

            plan.items.append(
                RepositoryPlanItem(
                    photo=photo,
                    source_path=src,
                    target_path=candidate,
                    relative_folder=str(rel_dir),
                    status="planned",
                    reason="移动入仓" if eff_mode == "move" else "复制入仓",
                    sidecars=item_sidecars,
                )
            )

        return plan

    def execute_plan(self, plan: RepositoryPlan) -> RepositoryExecutionReport:
        """Execute a dry-run *plan* (move or copy), transfer sidecars, update SQLite paths, and log undo batch."""
        report = RepositoryExecutionReport(batch_id=None, mode=plan.mode)
        root = Path(plan.config.root_dir.strip()).expanduser().resolve()
        root.mkdir(parents=True, exist_ok=True)
        self.db.add_watched_folder(root)

        batch_records: list[tuple[int | None, str, str]] = []
        for item in plan.items:
            if item.status != "planned":
                report.skipped += 1
                continue
            src = item.source_path
            dst = item.target_path
            try:
                dst.parent.mkdir(parents=True, exist_ok=True)
                if plan.mode == "move":
                    # Pre-check DB target path collision before touching files on disk
                    if item.photo.photo_id is not None:
                        conflict = self.db.get_photo_by_path(str(dst))
                        if conflict is not None and conflict.photo_id != item.photo.photo_id:
                            raise RuntimeError(f"目标路径已在图库索引中存在冲突：{dst.name}")
                    shutil.move(str(src), str(dst))
                    if item.photo.photo_id is not None:
                        try:
                            self.db.update_photo_file_path(item.photo.photo_id, dst)
                        except Exception:
                            # Roll back disk move if SQLite update fails so DB and filesystem never diverge
                            if dst.exists() and not src.exists():
                                shutil.move(str(dst), str(src))
                            raise
                    report.moved_paths[str(src)] = str(dst)
                else:
                    shutil.copy2(str(src), str(dst))
                batch_records.append((item.photo.photo_id, str(src), str(dst)))
                report.succeeded += 1
            except Exception as exc:
                report.failed += 1
                report.errors.append((src.name, str(exc)))
                continue

            # Synchronously move/copy matching sidecar files (.acr, .xmp, .dop, etc.) into the same folder
            for sc_src, sc_dst in item.sidecars:
                if not sc_src.exists():
                    continue
                try:
                    sc_dst.parent.mkdir(parents=True, exist_ok=True)
                    if plan.mode == "move":
                        shutil.move(str(sc_src), str(sc_dst))
                        report.moved_paths[str(sc_src)] = str(sc_dst)
                    else:
                        shutil.copy2(str(sc_src), str(sc_dst))
                    batch_records.append((None, str(sc_src), str(sc_dst)))
                    report.sidecar_succeeded += 1
                except Exception as exc:
                    report.sidecar_failed += 1
                    report.errors.append((sc_src.name, str(exc)))

        if batch_records:
            report.batch_id = self.db.create_repository_batch(
                mode=plan.mode,
                root_dir=str(root),
                template=plan.config.format_template_summary(),
                items=batch_records,
                photo_count=report.succeeded,
            )
        return report

    def undo_batch(self, batch_id: int) -> RepositoryUndoReport:
        """Undo a previous move or copy repository batch (including sidecars) and clean up empty directories."""
        batches = {int(b["id"]): b for b in self.db.list_repository_batches(limit=200)}
        batch = batches.get(int(batch_id))
        if batch is None:
            return RepositoryUndoReport(batch_id=batch_id, mode="unknown", failed=1, errors=[("", "未找到该入仓批次")])
        if int(batch["is_undone"]):
            return RepositoryUndoReport(batch_id=batch_id, mode=str(batch["mode"]), restored=0)

        mode = str(batch["mode"])
        root_dir = Path(str(batch["root_dir"]))
        items = self.db.get_repository_batch_items(batch_id)
        report = RepositoryUndoReport(batch_id=batch_id, mode=mode)

        for row in reversed(items):
            pid = row["photo_id"]
            src = Path(str(row["source_path"]))
            dst = Path(str(row["target_path"]))
            is_sidecar = pid is None and dst.suffix.lower() in SIDECAR_EXTENSIONS
            try:
                if mode == "move":
                    if not dst.exists():
                        report.failed += 1
                        report.errors.append((dst.name, "仓库中目标文件已不存在，无法移回"))
                        continue
                    if src.exists():
                        report.failed += 1
                        report.errors.append((src.name, "原路径已存在同名文件，为防覆盖已跳过"))
                        continue
                    src.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(dst), str(src))
                    if pid is not None:
                        self.db.update_photo_file_path(int(pid), src)
                    _cleanup_empty_parents(dst.parent, root_dir)
                    if is_sidecar:
                        report.sidecar_restored += 1
                    else:
                        report.restored += 1
                elif mode == "copy":
                    if dst.exists():
                        dst.unlink()
                    _cleanup_empty_parents(dst.parent, root_dir)
                    if is_sidecar:
                        report.sidecar_restored += 1
                    else:
                        report.restored += 1
            except Exception as exc:
                report.failed += 1
                report.errors.append((dst.name, str(exc)))

        if report.failed == 0:
            self.db.mark_repository_batch_undone(batch_id)
        return report
