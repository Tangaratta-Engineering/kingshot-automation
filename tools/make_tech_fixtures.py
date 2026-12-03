"""Build DERIVED (layout-only, NOT native) 720x1280 fixtures from the user's Tech Research
screenshots (user_screenshots/Tech_Research*.png).

The screenshots are not native: Tech_Research.png is a BlueStacks WINDOW capture (title bar,
toolbar and side strip around the game), the others are ~690x1226 crops of the game. Each one
is cropped to the game area (CROPS, x0 y0 x1 y1 in source pixels; None = whole image) and
resized to 720x1280. Geometry is therefore only approximate (a few percent off a native
capture): the outputs are for parser/sequence tests only. Replace them with native captures
(see tests/fixtures/README.md).

Run from the project root:  python tools/make_tech_fixtures.py
"""
from __future__ import annotations

from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "user_screenshots"
OUT = ROOT / "tests" / "fixtures" / "derived"
W, H = 720, 1280

# source -> (output name, crop box x0, y0, x1, y1 or None)
MAPPING = {
    "Tech_Research.png": ("tech_panel_idle.png", (9, 46, 697, 1262)),
    "Tech_Research_2.png": ("tech_academy_menu.png", None),
    "Tech_Research_3.png": ("tech_tree.png", None),
    "Tech_Research_4.png": ("tech_node_popup.png", None),
    "Tech_Research_5.png": ("tech_tree_in_progress.png", None),
}


def to_frame(img, crop):
    if crop is not None:
        x0, y0, x1, y1 = crop
        img = img[y0:y1, x0:x1]
    return cv2.resize(img, (W, H), interpolation=cv2.INTER_AREA)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for src, (dst, crop) in MAPPING.items():
        img = cv2.imread(str(SRC / src), cv2.IMREAD_COLOR)
        if img is None:
            raise SystemExit(f"cannot read {SRC / src}")
        cv2.imwrite(str(OUT / dst), to_frame(img, crop))
        print(f"{src} -> {OUT / dst}")


if __name__ == "__main__":
    main()
