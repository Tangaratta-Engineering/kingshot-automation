"""Cut ksbot/templates/*.png from the native fixtures in tests/fixtures/.

Run:  python tools/cut_templates.py  (from the project venv)
Boxes are (x, y, w, h) in native 720x1280 pixels. Templates are matched in grayscale
(UI overlay graphics are not tinted by the day/night cycle; see vision.match_template).
"""
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures"
OUT = ROOT / "ksbot" / "templates"

# name -> (fixture, box)
TEMPLATES = {
    # white right-pointing chevron on the closed left-edge tab (no red dot in the box)
    "panel_tab_right": ("home.png", (3, 532, 22, 36)),
    # white left-pointing chevron on the open panel's tab
    "panel_tab_left": ("home_panel_open.png", (454, 532, 22, 36)),
    # teal back arrow, top left of Alliance / War screens
    "back_arrow": ("alliance.png", (14, 14, 72, 54)),
    # white X in the tan title bar of the Auto-Join dialog
    "close_x": ("auto_join_locked.png", (650, 126, 36, 36)),
    # teal hex arrow of a queue row (Cavalry row: no red-dot badge on it)
    "queue_arrow": ("home_panel_open.png", (382, 612, 46, 50)),
    # crossed-swords icon of the "War" tile on the Alliance screen (its label is mis-OCRed)
    "war_tile_icon": ("alliance.png", (44, 644, 72, 70)),
}


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, (fixture, (x, y, w, h)) in TEMPLATES.items():
        img = cv2.imread(str(FIXTURES / fixture))
        if img is None:
            raise SystemExit(f"missing fixture {fixture}")
        cv2.imwrite(str(OUT / f"{name}.png"), img[y:y + h, x:x + w])
        print(f"{name}.png <- {fixture} {x},{y},{w},{h}")


if __name__ == "__main__":
    main()
