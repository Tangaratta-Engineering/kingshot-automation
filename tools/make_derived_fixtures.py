"""Build DERIVED (approximate, NOT native) 720x1280 fixtures from the user's cropped images.

The user's training screenshots in user_screenshots/*.webp are cropped/scaled captures of
varying size (~636-703 px wide). Each is resized to width 720 preserving the aspect ratio,
then placed top-aligned on a 720x1280 canvas: shorter images are padded at the bottom with a
neutral dark colour, taller ones are cropped at the bottom. The geometry is therefore only
approximate (a few percent off a native capture); the outputs are used for parser and
sequence tests only. Replace them with native captures (see tests/fixtures/README.md).

Run from the project root:  python tools/make_derived_fixtures.py
"""
from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "user_screenshots"
OUT = ROOT / "tests" / "fixtures" / "derived"
PAD_BGR = (40, 32, 28)  # neutral dark
W, H = 720, 1280

MAPPING = {
    "training_2_barracks_menu_train.webp": "building_menu_train.png",
    "training_3_train_screen.webp": "training_screen_hand.png",
    "training_4_training_started.webp": "training_in_progress.png",
    "replenish resources.png": "get_more_replenish.png",
}


def to_frame(img: np.ndarray) -> np.ndarray:
    h, w = img.shape[:2]
    scaled = cv2.resize(img, (W, round(h * W / w)), interpolation=cv2.INTER_AREA)
    canvas = np.full((H, W, 3), PAD_BGR, np.uint8)
    n = min(H, scaled.shape[0])
    canvas[:n] = scaled[:n]
    return canvas


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for src, dst in MAPPING.items():
        img = cv2.imread(str(SRC / src), cv2.IMREAD_COLOR)
        if img is None:
            raise SystemExit(f"cannot read {SRC / src}")
        cv2.imwrite(str(OUT / dst), to_frame(img))
        print(f"{src} -> {OUT / dst}")


if __name__ == "__main__":
    main()
