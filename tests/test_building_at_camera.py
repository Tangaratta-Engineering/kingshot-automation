"""building_at_camera: the one building tap that collects finished troops (bubble above it)."""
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
from ksbot.vision import boxes_overlap, gem_icon_in_region, ocr

FIX = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 12, 3, 19, 0, 0)
BUBBLES = ["building_bubble_stable_after_arrow_native", "building_bubble_barracks_after_tick_native"]


def frame(name, fid=1):
    img = cv2.imread(str(FIX / f"{name}.png"))
    assert img is not None, name
    return Frame(img, fid, NOW)


def natives():
    for p in sorted(FIX.glob("*.png")):
        img = cv2.imread(str(p))
        if img is not None and img.shape[:2] == (1280, 720):
            yield p.stem


@pytest.mark.parametrize("name", BUBBLES)
def test_offered_on_both_real_captures_after_a_tap(name):
    f = frame(name)
    assert S.identify(f) is Screen.HOME
    t = S.parse_building_at_camera(f, after_tap=True)
    assert t is not None and (t.kind, t.name, t.frame_id) == ("nav", "building_at_camera", f.id)
    assert "building_at_camera" in NAV_TARGETS
    x, y, w, h = t.box
    assert 270 <= x and x + w <= 420 and 480 <= y and y + h <= 650  # the body at the screen centre
    assert y > 150 and y + h < 1000 and 100 < x and x + w < 600  # clear of HUD, bottom nav, side tabs
    # the glove sits above the body: almost no glove-white/grey pixels inside the tap box
    crop = f.image[y:y + h, x:x + w]
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    outline = (hsv[..., 2] <= 45).mean()
    assert outline < 0.25


@pytest.mark.parametrize("name", BUBBLES)
def test_never_offered_without_the_tap_context(name):
    assert S.parse_building_at_camera(frame(name)) is None
    assert S.parse_building_at_camera(frame("home")) is None


def test_never_offered_on_any_other_screen_even_with_tap_context():
    for name in natives():
        f = frame(name)
        t = S.parse_building_at_camera(f, after_tap=True)
        if S.identify(f) is Screen.HOME:
            continue  # plain city frames are decided by the caller's tap context (tested above)
        assert t is None, name  # world map, panel, menus, sheets, popups, disconnected, training


@pytest.mark.parametrize("name", BUBBLES)
def test_gate_accepts_even_where_blue_roofs_trip_the_gem_check(tmp_path, name):
    f = frame(name)
    assert gem_icon_in_region(f.image, S.R.CAMERA_BUILDING_BOX) is True  # why it is exempt
    for seed in range(15):
        dev = FakeDevice([f.image])
        dev.screenshot()
        gate = TapGate(dev, live=True, stop_file=tmp_path / "STOP", budget=Budget(99, 99),
                       gem_check=gem_icon_in_region, shots_dir=tmp_path / "s", rng=random.Random(seed))
        t = S.parse_building_at_camera(dev.last_frame, after_tap=True)
        assert gate.tap(t, reason="test").refused is None
        x, y, w, h = t.box
        px, py = dev.taps[0]
        assert x <= px <= x + w and y <= py <= y + h


def test_exemption_is_only_for_this_target_and_text_or_stale_still_refuse(tmp_path):
    f = frame(BUBBLES[0])
    dev = FakeDevice([f.image])
    dev.screenshot()
    gate = TapGate(dev, live=True, stop_file=tmp_path / "STOP", budget=Budget(99, 99),
                   gem_check=gem_icon_in_region, shots_dir=tmp_path / "s", rng=random.Random(1))
    box = S.R.CAMERA_BUILDING_BOX
    fid = dev.last_frame.id
    assert gate.tap(Target("nav", "queue_arrow", box, fid), reason="t").refused  # gem check applies
    assert gate.tap(Target("nav", "building_at_camera", box, fid + 5), reason="t").refused  # stale
    assert gate.tap(Target("nav", "building_at_camera", box, fid, ("Buy",)), reason="t").refused
    assert gate.tap(Target("nav", "building_at_camera", box, fid, ("1,200",)), reason="t").refused
    assert dev.taps == []


def test_text_in_the_box_means_no_target():
    f = frame(BUBBLES[0])
    img = f.image.copy()
    x, y, w, h = S.R.CAMERA_BUILDING_BOX
    cv2.putText(img, "Buy", (x + 10, y + 60), cv2.FONT_HERSHEY_SIMPLEX, 1.4, (255, 255, 255), 4)
    assert S.parse_building_at_camera(Frame(img, 2, NOW), after_tap=True) is None
