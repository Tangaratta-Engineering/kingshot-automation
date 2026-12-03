"""Unit tests for ksbot.vision against the native fixtures."""
from datetime import timedelta
from pathlib import Path

import cv2
import pytest

from ksbot import regions as R
from ksbot.vision import (
    button_body,
    find_text,
    gem_icon_in_region,
    match_template,
    match_template_all,
    ocr,
    parse_amount,
    parse_duration,
    tokens_in_box,
)

FIX = Path(__file__).parent / "fixtures"
_images: dict[str, object] = {}


def load(name):
    if name not in _images:
        img = cv2.imread(str(FIX / f"{name}.png"))
        assert img is not None, f"fixture {name}.png missing"
        _images[name] = img
    return _images[name]


def need(name):
    if not (FIX / f"{name}.png").exists():
        pytest.skip(f"missing fixture tests/fixtures/{name}.png (capture it natively at 720x1280)")
    return load(name)


@pytest.mark.parametrize("text,expected", [
    ("02:28:28", timedelta(hours=2, minutes=28, seconds=28)),
    ("00:35:00", timedelta(minutes=35)),
    ("Idle(00:52:52 Remaining)", timedelta(minutes=52, seconds=52)),
    ("Idle(00:53:37Remaining)", timedelta(minutes=53, seconds=37)),
    ("Auto-Join time remaining: 07:59:48", timedelta(hours=7, minutes=59, seconds=48)),
    ("12:34", timedelta(minutes=12, seconds=34)),
    ("1d 02:03:04", timedelta(days=1, hours=2, minutes=3, seconds=4)),
    ("1d02:03:04", timedelta(days=1, hours=2, minutes=3, seconds=4)),
    ("02 28 28", timedelta(hours=2, minutes=28, seconds=28)),
    ("O2:28:28", timedelta(hours=2, minutes=28, seconds=28)),
    ("00:56:30", timedelta(minutes=56, seconds=30)),
])
def test_parse_duration_ok(text, expected):
    assert parse_duration(text) == expected


@pytest.mark.parametrize("text", [
    "", "Locked", "Upgrade", "No. 19", "2.09M", "99:99:99", "02:75:10", "2 10", "1,762,068",
    "Team rewards claimed: 0/50", "1d 12:30",
])
def test_parse_duration_none(text):
    assert parse_duration(text) is None


@pytest.mark.parametrize("text,expected", [
    ("99,093", 99093), ("110,000", 110000), ("9.96M", 9_960_000), ("98.88K", 98_880),
    ("320K", 320_000), ("1.50", None), ("abc", None),
])
def test_parse_amount(text, expected):
    assert parse_amount(text) == expected


def test_ocr_tokens_and_helpers():
    img = load("auto_join_running")
    tokens = ocr(img)
    assert ocr(img) == tokens  # cached, identical
    hit = find_text(tokens, r"timeremaining")
    assert len(hit) == 1 and "07:59:48" in hit[0].text
    assert find_text(tokens, r"^restart$", R.AUTO_JOIN_BUTTONS)
    assert not find_text(tokens, r"^restart$", R.HEADER_BAND)
    in_box = tokens_in_box(tokens, (400, 1060, 200, 70))
    assert [t.text for t in in_box] == ["Restart"]
    region = ocr(img, R.AUTO_JOIN_BUTTONS)
    assert {t.text for t in region} == {"Stop", "Restart"}


@pytest.mark.parametrize("name", ["home", "home_panel_closed"])
def test_template_panel_tab_day_and_night(name):
    img = load(name)
    hit = match_template(img, "panel_tab_right", R.PANEL_TAB_CLOSED_SEARCH, 0.8)
    assert hit is not None and hit[0] > 0.95
    x, y, w, h = hit[1]
    assert abs(x + w // 2 - 14) <= 4 and abs(y + h // 2 - 550) <= 8
    # the open-panel chevron must not match a closed tab
    assert match_template(img, "panel_tab_left", R.PANEL_TAB_OPEN_SEARCH, 0.8) is None


def test_template_panel_tab_open():
    hit = match_template(load("home_panel_open"), "panel_tab_left", R.PANEL_TAB_OPEN_SEARCH, 0.8)
    assert hit is not None
    x, y, w, h = hit[1]
    assert abs(x + w // 2 - 463) <= 5 and abs(y + h // 2 - 550) <= 8


def test_template_queue_arrows_found_for_every_row():
    arrows = match_template_all(load("home_panel_open"), "queue_arrow", R.PANEL_ARROW_COLUMN, 0.8)
    ys = [b[1] + b[3] // 2 for _, b in arrows]
    assert len(ys) == 6  # 2 building + 3 troops + 1 tech
    assert all(abs(b[0] + b[2] // 2 - 405) <= 3 for _, b in arrows)
    assert abs(ys[0] - 378) <= 4 and abs(ys[1] - 450) <= 4


def test_button_body_enable_excludes_stop():
    img = load("auto_join_locked")
    tokens = ocr(img)
    enable = find_text(tokens, r"^enable$")[0]
    stop = find_text(tokens, r"^stop$")[0]
    bx, by, bw, bh = button_body(img, enable.box)
    sx, sy, sw, sh = stop.box
    assert bx > sx + sw  # starts right of the Stop label
    assert bx >= 320 and bx + bw <= 690
    assert bw > enable.box[2] * 2 and bh >= 60  # grew to the whole button
    assert bx <= enable.box[0] and bx + bw >= enable.box[0] + enable.box[2]


def test_button_body_restart_and_autojoin():
    img = load("auto_join_running")
    restart = find_text(ocr(img), r"^restart$")[0]
    x, y, w, h = button_body(img, restart.box)
    assert 320 <= x <= 345 and 640 <= x + w <= 690
    img = load("war_rally")
    aj = find_text(ocr(img), r"^auto-?join$", R.WAR_AUTO_JOIN_BUTTON)[0]
    x, y, w, h = button_body(img, aj.box)
    assert w > 240 and h > 60  # red notification dot does not shrink it much


def _button_box(name, pattern, region=None):
    img = load(name)
    return img, button_body(img, find_text(ocr(img), pattern, region)[0].box)


@pytest.mark.parametrize("name,pattern,region", [
    ("auto_join_locked", r"^enable$", None),
    ("auto_join_running", r"^restart$", None),
    ("war_rally", r"^auto-?join$", R.WAR_AUTO_JOIN_BUTTON),
])
def test_gem_icon_false_on_teal_buttons(name, pattern, region):
    img, box = _button_box(name, pattern, region)
    assert gem_icon_in_region(img, box) is False


def test_gem_icon_false_on_queue_arrows():
    img = load("home_panel_open")
    for _, box in match_template_all(img, "queue_arrow", R.PANEL_ARROW_COLUMN, 0.8):
        assert gem_icon_in_region(img, box) is False


def test_gem_icon_true_on_hud_gem():
    for name in ("home", "home_panel_open", "home_panel_closed"):
        assert gem_icon_in_region(load(name), R.HUD_GEM) is True


def test_gem_icon_margin_catches_neighbouring_gem():
    img = load("home")
    x, y, w, h = R.HUD_GEM
    hsv = cv2.cvtColor(img[y:y + h, x:x + w], cv2.COLOR_BGR2HSV)
    blue = (hsv[..., 0] >= 96) & (hsv[..., 0] <= 125) & (hsv[..., 1] >= 90) & (hsv[..., 2] >= 120)
    left = x + int(blue.any(axis=0).argmax())  # leftmost gem pixel
    assert gem_icon_in_region(img, (left - 43, y, 40, h)) is True  # 3 px gap: inside the 12 px margin
    assert gem_icon_in_region(img, (left - 70, y, 40, h)) is False  # 30 px gap: outside


def test_gem_icon_failsafe_on_bad_box():
    img = load("home")
    assert gem_icon_in_region(img, (0, 0, 0, 0)) is True
    assert gem_icon_in_region(img, (5000, 5000, 10, 10)) is True


# ---- fixtures not captured yet --------------------------------------------------------

def test_gem_guard_on_native_upgrade_screen():
    img = need("finish_button_gem")
    tokens = ocr(img)
    finish = find_text(tokens, r"^finish")[0]
    assert gem_icon_in_region(img, button_body(img, finish.box)) is True
    upgrade = [t for t in find_text(tokens, r"^upgrade") if "bonus" not in t.compact][0]
    assert gem_icon_in_region(img, button_body(img, upgrade.box)) is False
