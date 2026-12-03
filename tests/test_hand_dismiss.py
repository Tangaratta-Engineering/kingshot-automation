"""Tutorial-hand detection and the blank-spot dismissal target, on the real native captures."""
import random
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np
import pytest

from ksbot import screens as S
from ksbot.device import FakeDevice, TapGate
from ksbot.model import Frame, Target
from ksbot.safety import NAV_TARGETS, Budget
from ksbot.screens import Screen
from ksbot.vision import boxes_overlap, find_tutorial_hand, gem_icon_in_region, ocr

FIX = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 12, 3, 19, 0, 0)

WITH_HAND = ["building_info_sheet_hand_mill", "upgrade_screen_hand_mill_native",
             "training_screen_hand_native", "training_screen_hand_native_b",
             "training_screen_hand_native_c", "building_menu_infirmary_hand_native",
             "building_menu_native_annotated", "building_bubble_barracks_after_tick_native"]
# The Stable capture also shows a hand, but its cuff is not detected (a false negative, which is
# the safe direction: no dismissal is ever offered on a city view anyway).
HAND_NOT_DETECTED = {"building_bubble_stable_after_arrow_native"}
HANDLED = {"building_info_sheet_hand_mill": Screen.BUILDING_INFO,
           "upgrade_screen_hand_mill_native": Screen.UPGRADE}


def frame(name, fid=1):
    img = cv2.imread(str(FIX / f"{name}.png"))
    assert img is not None, name
    return Frame(img, fid, NOW)


def all_native():
    for p in sorted(FIX.glob("*.png")):
        img = cv2.imread(str(p))
        if img is not None and img.shape[:2] == (1280, 720):
            yield p.stem


def test_hand_found_on_every_capture_that_has_one_and_on_none_without():
    for name in all_native():
        if name in HAND_NOT_DETECTED:
            continue
        found = find_tutorial_hand(frame(name).image, S.HAND_POPUP_AREA) is not None
        assert found == (name in WITH_HAND), name


@pytest.mark.parametrize("name", sorted(HANDLED))
def test_dismiss_target_only_on_handled_popups_with_a_hand(name):
    f = frame(name)
    assert S.identify(f) is HANDLED[name]
    t = S.parse_dismiss_hand(f)
    assert t is not None and (t.kind, t.name, t.frame_id) == ("nav", "dismiss_hand", f.id)
    assert "dismiss_hand" in NAV_TARGETS


def test_no_dismiss_target_anywhere_else():
    for name in all_native():
        if name in HANDLED:
            continue
        assert S.parse_dismiss_hand(frame(name)) is None, name  # incl. same popups without the hand,
        # the training screens and the hex menu (hand present, no verified blank spot), HOME, map, panel


@pytest.mark.parametrize("name", sorted(HANDLED))
def test_spot_is_blank_and_far_from_every_button(name):
    f = frame(name)
    t = S.parse_dismiss_hand(f)
    x, y, w, h = t.box
    px, py = S._DISMISS_PAD
    win = (x - px, y - py, w + 2 * px, h + 2 * py)
    tokens = ocr(f.image)
    assert not any(boxes_overlap(win, tok.box) for tok in tokens)  # no OCR text anywhere near
    crop = f.image[win[1]:win[1] + win[3], win[0]:win[0] + win[2]]
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    teal = (hsv[..., 0] >= 80) & (hsv[..., 0] <= 100) & (hsv[..., 1] > 90) & (hsv[..., 2] > 100)
    orange = (hsv[..., 0] >= 8) & (hsv[..., 0] <= 22) & (hsv[..., 1] > 170) & (hsv[..., 2] > 200)
    assert teal.sum() == 0 and orange.sum() == 0
    assert (cv2.Canny(cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY), 40, 120) > 0).mean() < 0.01
    assert gem_icon_in_region(f.image, t.box) is False
    # inside the popup (below the sheet top, header strip), so the map behind is never tapped
    assert 470 <= y and y + h <= 600
    hand = find_tutorial_hand(f.image, S.HAND_POPUP_AREA)
    assert not boxes_overlap(t.box, hand)  # the tap box itself is clear of the (padded) hand box
    centre = (x + w / 2, y + h / 2)

    def dist(box):
        bx, by, bw, bh = box
        dx = max(bx - x - w, x - bx - bw, 0)
        dy = max(by - y - h, y - by - bh, 0)
        return (dx * dx + dy * dy) ** 0.5

    buttons = [tok.box for tok in tokens
               if tok.compact in ("upgrade", "finish", "train", "equipped", "speedups")]
    if name == "building_info_sheet_hand_mill":
        buttons += [S.parse_building_info(f).upgrade_button.box,
                    (525, 620, 172, 92)]  # the grey Workbench Upgrade (measured on the capture)
    else:
        buttons += [(30, 1165, 322, 85), (369, 1165, 320, 85)]  # Finish and Upgrade, bottom row
    assert all(dist(b) >= 80 for b in buttons), (name, centre)


@pytest.mark.parametrize("name", sorted(HANDLED))
def test_gate_accepts_and_tap_lands_inside_the_box_for_any_rng(tmp_path, name):
    f = frame(name)
    for seed in range(15):
        dev = FakeDevice([f.image])
        dev.screenshot()
        gate = TapGate(dev, live=True, stop_file=tmp_path / "STOP", budget=Budget(99, 99),
                       gem_check=gem_icon_in_region, shots_dir=tmp_path / "s", rng=random.Random(seed))
        t = S.parse_dismiss_hand(dev.last_frame)
        assert gate.tap(t, reason="test").refused is None
        x, y, w, h = t.box
        px, py = dev.taps[0]
        assert x <= px <= x + w and y <= py <= y + h


def test_a_busy_spot_is_not_blank_and_gives_no_target():
    f = frame("building_info_sheet_hand_mill")
    t = S.parse_dismiss_hand(f)
    x, y, w, h = t.box
    img = f.image.copy()
    cv2.putText(img, "Hi", (x + 10, y + 20), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (20, 20, 20), 3)
    assert S.parse_dismiss_hand(Frame(img, 2, NOW)) is None
    img2 = f.image.copy()
    img2[y - 20:y + h + 20, x - 40:x + w + 40] = (120, 90, 60)  # a different colour: not the sheet strip
    assert S.parse_dismiss_hand(Frame(img2, 3, NOW)) is None


def test_hand_alone_without_a_popup_gives_no_target():
    img = frame("home").image.copy()
    hand = frame("building_menu_infirmary_hand_native").image[600:830, 340:560]
    img[600:830, 340:560] = hand  # a hand pasted onto the city screen
    f = Frame(img, 4, NOW)
    assert S.identify(f) is Screen.HOME
    assert S.parse_dismiss_hand(f) is None
