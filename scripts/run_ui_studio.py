"""Launch the standalone BirdGalleryStudio UI Widget Showcase & Live Tuner."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from bird_gallery.gui.ui_studio import launch_ui_studio  # noqa: E402


if __name__ == "__main__":
    target = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else None
    raise SystemExit(launch_ui_studio(target_dir=target))
