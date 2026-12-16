"""Sync and optimize bird sticker icons for all China species from huashu-bird-sticker into data/mini_stickers."""

from __future__ import annotations

import concurrent.futures
import csv
import json
import shutil
import sys
from pathlib import Path

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from bird_gallery.taxonomy import BIRDREPORT_SYNONYM_TO_SCI  # noqa: E402

HUASHU_STICKERS = Path(r"C:\Users\cuteh\.gemini\antigravity\scratch\huashu-bird-sticker\stickers")
BYB_BIRDS_1000_JSON = Path(r"C:\Users\cuteh\.gemini\antigravity\scratch\big-year-birding\birds_1000.json")

TAXONOMY_CSV = REPO_ROOT / "data" / "taxonomy_cn.csv"
MINI_DIR = REPO_ROOT / "data" / "mini_stickers"
ALIASES_JSON = REPO_ROOT / "data" / "sticker_aliases.json"


def _index_huashu_stickers(root: Path) -> tuple[dict[str, Path], dict[str, Path]]:
    """Index all .webp files recursively under huashu-bird-sticker/stickers."""
    by_stem: dict[str, Path] = {}
    by_lower: dict[str, Path] = {}
    for p in sorted(root.rglob("*.webp")):
        by_stem[p.stem] = p
        by_lower[p.stem.lower()] = p
    return by_stem, by_lower


def _resolve_huashu_path(
    scientific_name: str,
    by_stem: dict[str, Path],
    by_lower: dict[str, Path],
) -> Path | None:
    """Resolve a scientific name to its huashu sticker file (exact or genus/subspecies fallback)."""
    sci = scientific_name.strip()
    if not sci:
        return None
    stem = sci.replace(" ", "_")
    if stem in by_stem:
        return by_stem[stem]
    if stem.lower() in by_lower:
        return by_lower[stem.lower()]

    parts = sci.split()
    if len(parts) >= 2:
        genus, epithet = parts[0].lower(), parts[1].lower()
        # Match subspecies file like Saxicola_maurus.stejnegeri.webp for Saxicola stejnegeri
        prefix = f"{genus}_"
        suffix = f".{epithet}"
        for low_stem, path in by_lower.items():
            if low_stem.startswith(prefix) and low_stem.endswith(suffix):
                return path
        # Match nominate/subspecies prefix like Genus_species.subsp.webp
        dot_prefix = f"{stem.lower()}."
        for low_stem, path in by_lower.items():
            if low_stem.startswith(dot_prefix):
                return path
    return None


def _convert_one(task: tuple[Path, Path]) -> int:
    src_path, dst_path = task
    with Image.open(src_path) as im:
        rgba = im.convert("RGBA")
        # Auto-crop transparent padding so the bird fills the small sidebar icon nicely
        bbox = rgba.getbbox()
        if bbox:
            rgba = rgba.crop(bbox)
        # Fit into a square 56x56 RGBA canvas centered
        canvas = Image.new("RGBA", (56, 56), (0, 0, 0, 0))
        rgba.thumbnail((54, 54), Image.Resampling.LANCZOS)
        ox = (56 - rgba.width) // 2
        oy = (56 - rgba.height) // 2
        canvas.paste(rgba, (ox, oy), rgba)
        canvas.save(dst_path, format="WEBP", quality=82, method=4)
    return dst_path.stat().st_size


def main() -> None:
    if not HUASHU_STICKERS.is_dir():
        raise FileNotFoundError(f"Huashu sticker directory not found: {HUASHU_STICKERS}")
    if not TAXONOMY_CSV.is_file():
        raise FileNotFoundError(f"Taxonomy CSV not found: {TAXONOMY_CSV}")

    by_stem, by_lower = _index_huashu_stickers(HUASHU_STICKERS)
    print(f"Indexed {len(by_stem)} source stickers from {HUASHU_STICKERS}")

    with TAXONOMY_CSV.open("r", encoding="utf-8-sig", newline="") as f:
        china_rows = [r for r in csv.DictReader(f) if str(r.get("in_china", "")).strip() == "1"]

    tasks: list[tuple[Path, Path]] = []
    by_cn: dict[str, str] = {}
    by_sci: dict[str, str] = {}
    generated_stems: set[str] = set()
    missing: list[tuple[str, str]] = []

    if MINI_DIR.exists():
        shutil.rmtree(MINI_DIR)
    MINI_DIR.mkdir(parents=True, exist_ok=True)

    for row in china_rows:
        sci = str(row.get("scientific_name") or "").strip()
        cn = str(row.get("common_name_cn") or "").strip()
        if not sci:
            continue
        src = _resolve_huashu_path(sci, by_stem, by_lower)
        if src is None:
            missing.append((cn, sci))
            continue

        target_stem = sci.replace(" ", "_")
        dst = MINI_DIR / f"{target_stem}.webp"
        if target_stem not in generated_stems:
            tasks.append((src, dst))
            generated_stems.add(target_stem)
        if cn:
            by_cn[cn] = target_stem
        by_sci[sci.lower()] = target_stem

    if not tasks:
        raise RuntimeError("No China species matched any stickers!")

    with Image.open(tasks[0][0]) as sample:
        print(f"Sample sticker: {tasks[0][0].name}, size={sample.size}, mode={sample.mode}")

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        sizes = list(pool.map(_convert_one, tasks))

    total_mb = sum(sizes) / (1024 * 1024)
    print(
        f"Converted {len(tasks)}/{len(china_rows)} China bird mini stickers -> {MINI_DIR} ({total_mb:.2f} MB)"
    )
    if missing:
        print(f"Missing ({len(missing)}): {missing[:20]}")

    # Add China BirdReport synonym mappings (e.g. 黄斑苇鳽, 白额燕尾, 东亚石䳭, 小鸊鷉)
    for syn_key, target_sci in BIRDREPORT_SYNONYM_TO_SCI.items():
        stem = by_sci.get(target_sci.lower())
        if not stem:
            continue
        if syn_key.isascii():
            by_sci.setdefault(syn_key.lower(), stem)
        else:
            by_cn.setdefault(syn_key, stem)

    # Preserve additional Chinese common name aliases from birds_1000.json (e.g. 红原鸡 -> Gallus_gallus)
    if BYB_BIRDS_1000_JSON.is_file():
        b1000 = json.loads(BYB_BIRDS_1000_JSON.read_text(encoding="utf-8"))
        for item in b1000:
            sp_id = str(item.get("species_id") or "").strip()
            sci_val = str(item.get("scientific_name") or "").strip().lower()
            resolved_stem = (
                sp_id
                if sp_id in generated_stems
                else by_sci.get(sci_val)
            )
            if not resolved_stem:
                continue
            for cn_key in ("name", "ioc_zh"):
                cn_val = str(item.get(cn_key) or "").strip()
                if cn_val:
                    by_cn.setdefault(cn_val, resolved_stem)
            if sci_val:
                by_sci.setdefault(sci_val, resolved_stem)

    ALIASES_JSON.write_text(
        json.dumps({"by_cn": by_cn, "by_sci": by_sci}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"Wrote {ALIASES_JSON} (by_cn={len(by_cn)}, by_sci={len(by_sci)})")


if __name__ == "__main__":
    main()
