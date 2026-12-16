"""Pack all 56x56 individual WebP files in data/mini_stickers into a single sprite atlas.

Outputs:
- data/stickers_atlas_anime.webp  (single RGBA WebP sprite sheet, 56x56 cells)
- data/sticker_aliases.json (preserves by_cn / by_sci and adds `atlas` cell index)
"""

from __future__ import annotations

import json
import math
from pathlib import Path

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = REPO_ROOT / "data"
MINI_DIR = DATA_DIR / "mini_stickers"
ATLAS_PATH = DATA_DIR / "stickers_atlas_anime.webp"
ALIASES_JSON = DATA_DIR / "sticker_aliases.json"
CELL_SIZE = 56


def pack_atlas(
    mini_dir: Path = MINI_DIR,
    atlas_path: Path = ATLAS_PATH,
    aliases_json: Path = ALIASES_JSON,
    cell_size: int = CELL_SIZE,
) -> dict:
    if not mini_dir.is_dir():
        raise FileNotFoundError(f"Sticker source folder not found: {mini_dir}")

    files = sorted(mini_dir.glob("*.webp"), key=lambda p: p.stem)
    if not files:
        raise RuntimeError(f"No .webp stickers found in {mini_dir}")

    count = len(files)
    cols = math.ceil(math.sqrt(count))
    rows = math.ceil(count / cols)
    width = cols * cell_size
    height = rows * cell_size

    atlas_img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    slots: dict[str, int] = {}

    for idx, src in enumerate(files):
        col = idx % cols
        row = idx // cols
        with Image.open(src) as im:
            rgba = im.convert("RGBA")
            if rgba.size != (cell_size, cell_size):
                canvas = Image.new("RGBA", (cell_size, cell_size), (0, 0, 0, 0))
                rgba.thumbnail((cell_size - 2, cell_size - 2), Image.Resampling.LANCZOS)
                ox = (cell_size - rgba.width) // 2
                oy = (cell_size - rgba.height) // 2
                canvas.paste(rgba, (ox, oy), rgba)
                rgba = canvas
            atlas_img.paste(rgba, (col * cell_size, row * cell_size), rgba)
        slots[src.stem] = idx

    atlas_path.parent.mkdir(parents=True, exist_ok=True)
    atlas_img.save(atlas_path, format="WEBP", quality=85, method=6)

    payload: dict = {}
    if aliases_json.is_file():
        payload = json.loads(aliases_json.read_text(encoding="utf-8"))

    atlas_meta = {
        "file": atlas_path.name,
        "cell_size": cell_size,
        "cols": cols,
        "rows": rows,
        "count": count,
        "slots": slots,
    }
    payload["atlas"] = atlas_meta
    aliases_json.write_text(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )

    atlas_mb = atlas_path.stat().st_size / (1024 * 1024)
    json_kb = aliases_json.stat().st_size / 1024
    print(
        f"[atlas] Packed {count} stickers into {atlas_path.name} "
        f"({width}x{height}, {cols}x{rows} grid, {atlas_mb:.2f} MB)"
    )
    print(f"[atlas] Updated {aliases_json.name} ({json_kb:.1f} KB)")
    return atlas_meta


if __name__ == "__main__":
    pack_atlas()
