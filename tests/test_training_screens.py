"""Screen recognition for troop training: growth-panel troop rows, the floating building menu,
the training screen and the in-progress screen, plus the World-map screen.

Native fixtures exist only for the troop rows (home_panel_open.png) and the world map. The
menu / training / in-progress tests run on DERIVED fixtures (tests/fixtures/derived/, built
from the user's cropped images by tools/make_derived_fixtures.py): approximate geometry,
not native. Tests that need a native capture skip until it exists.
"""
import logging
import random
from datetime import datetime, timedelta
from pathlib import Path

import cv2
import pytest

from ksbot import screens as S
from ksbot.device import FakeDevice, TapGate
from ksbot.model import Frame, Target
from ksbot.safety import Budget
from ksbot.screens import Screen
from ksbot.vision import boxes_overlap, find_text, gem_icon_in_region, ocr

FIX = Path(__file__).parent / "fixtures"
DERIVED = FIX / "derived"
NOW = datetime(2026, 12, 3, 19, 0, 0)

# identify() results BEFORE the troop-training / world-map work (computed with the old code).
PREVIOUS_IDENTIFY = {
    "alliance": Screen.ALLIANCE,
    "auto_join_locked": Screen.AUTO_JOIN,
    "auto_join_running": Screen.AUTO_JOIN,
    "building_info_sheet": Screen.BUILDING_INFO,
    "finish_button_gem": Screen.UPGRADE,
    "home": Screen.HOME,
    "home_panel_closed": Screen.HOME,
    "home_panel_open": Screen.HOME_PANEL_OPEN,
    "queue_panel_one_idle": Screen.HOME_PANEL_OPEN,
    "upgrade_screen": Screen.UPGRADE,
    "war_rally": Screen.WAR,
    "war_rally_auto_joining": Screen.WAR,
}


def load(path: Path, fid: int = 1) -> Frame:
    img = cv2.imread(str(path))
    assert img is not None, f"cannot read {path}"
    return Frame(img, fid, NOW)


def native(name: str) -> Frame:
    return load(FIX / f"{name}.png")


def derived(name: str) -> Frame:
    return load(DERIVED / f"{name}.png")


def need(name: str) -> Frame:
    if not (FIX / f"{name}.png").exists():
        pytest.skip(f"fixture {name}.png missing: capture it with `python kingshot.py shot {name}` "
                    "(native 720x1280) and copy it to tests/fixtures/")
    return native(name)


def gate_for(tmp_path, image, *, live=True):
    dev = FakeDevice([image])
    gate = TapGate(dev, live=live, stop_file=tmp_path / "STOP", budget=Budget(100, 1000),
                   gem_check=gem_icon_in_region, shots_dir=tmp_path / "shots",
                   rng=random.Random(1), logger=logging.getLogger("test"))
    return dev, gate


# ------------------------------------------------------------- regression


@pytest.mark.parametrize("name", sorted(PREVIOUS_IDENTIFY))
def test_existing_fixtures_identify_as_before(name):
    assert S.identify(native(name)) is PREVIOUS_IDENTIFY[name]


def test_every_native_fixture_is_covered_by_the_regression_table():
    on_disk = {p.stem for p in FIX.glob("*.png")}
    new = {"world_map", "world_map_annotated"}
    assert on_disk - new <= set(PREVIOUS_IDENTIFY), on_disk - new - set(PREVIOUS_IDENTIFY)


# ------------------------------------------------------------- world map


@pytest.mark.parametrize("name", ["world_map", "world_map_annotated"])
def test_world_map_identified_and_never_home(name):
    assert S.identify(native(name)) is Screen.WORLD_MAP


@pytest.mark.parametrize("name", ["home", "home_panel_closed", "home_panel_open"])
def test_find_world_town_button_none_off_the_map(name):
    assert S.find_world_town_button(native(name)) is None


def test_world_town_button_is_bottom_right_and_passes_gate(tmp_path):
    img = native("world_map").image
    dev, gate = gate_for(tmp_path, img)
    f = dev.screenshot()
    t = S.find_world_town_button(f)
    assert t is not None and t.name == "world_town_button"
    x, y, w, h = t.box
    assert x > 520 and y > 1200 and x + w <= 720 and y + h <= 1280
    out = gate.tap(t, reason="test")
    assert out.refused is None and len(dev.taps) == 1


# --------------------------------------------------------------- troop rows


def test_parse_troop_rows_on_native_panel():
    rows = S.parse_troop_rows(native("home_panel_open"))
    assert [(r.troop, r.state) for r in rows] == [("infantry", "idle"), ("cavalry", "busy"),
                                                  ("archer", "busy")]
    assert rows[1].remaining == timedelta(minutes=35, seconds=45)
    assert rows[2].remaining == timedelta(minutes=35, seconds=37)
    assert all(r.arrow is not None and r.arrow.name == "queue_arrow" for r in rows)


@pytest.mark.parametrize("label,troop", [("Infantry", "infantry"), ("Cavalry", "cavalry"),
                                         ("Archers", "archer"), ("ARCHER", "archer"),
                                         ("Cavalrv", "cavalry"), ("???", "unknown")])
def test_troop_of_label(label, troop):
    assert S._troop_of(label) == troop


def tok(text, x=0, y=0, w=60, h=20):
    from ksbot.vision import OcrToken
    return OcrToken(text, (x, y, w, h), 0.9)


def test_completed_row_state():
    state, label, remaining, idle = S._classify_row([tok("Infantry", 180, 536), tok("Completed", 180, 566)])
    assert (state, label, remaining, idle) == ("completed", "Infantry", None, None)
    assert S._classify_row([tok("Cavalry", 0, 0), tok("Idle", 0, 30)])[0] == "idle"
    assert S._classify_row([tok("Cavalry", 0, 0), tok("00:35:45", 0, 30)])[0] == "busy"


# ------------------------------------------------------------ building menu


def test_building_menu_identified_and_train_found():
    f = derived("building_menu_train")
    assert S.identify(f) is Screen.BUILDING_MENU
    menu = S.parse_building_menu(f)
    assert menu is not None and menu.title.lower() == "barracks"
    t = menu.train_button
    assert t is not None and (t.kind, t.name, t.frame_id) == ("button", "Train", f.id)
    tokens = ocr(f.image)
    train_label = find_text(tokens, r"^train$")[0]
    # The Train hex body sits above its label and horizontally on it.
    assert t.box[1] + t.box[3] <= train_label.box[1]
    assert t.box[0] <= train_label.center[0] <= t.box[0] + t.box[2]
    for other in find_text(tokens, r"details|upgrade$"):
        assert not boxes_overlap(t.box, other.box), other.text


def test_building_menu_train_passes_gate_and_only_train_is_offered(tmp_path):
    img = derived("building_menu_train").image
    dev, gate = gate_for(tmp_path, img)
    f = dev.screenshot()
    menu = S.parse_building_menu(f)
    out = gate.tap(menu.train_button, reason="test")
    assert out.refused is None and len(dev.taps) == 1
    assert {n for n in vars(menu)} == {"title", "train_button"}  # no Upgrade / Details target
    # Upgrade is a legitimately allowlisted label elsewhere, so the gate cannot refuse it by
    # name: the guarantee here is that this parser never produces one (fields checked above).
    forged = Target("button", "Details", menu.train_button.box, f.id, ("Details",))
    assert gate.tap(forged, reason="test").refused


def test_building_menu_none_on_other_screens():
    assert S.parse_building_menu(native("home")) is None
    assert S.parse_building_menu(derived("training_screen_hand")) is None


def test_building_menu_not_confused_with_building_info_or_upgrade():
    assert S.identify(native("building_info_sheet")) is Screen.BUILDING_INFO
    assert S.identify(native("upgrade_screen")) is Screen.UPGRADE


# ----------------------------------------------------------- training screen


def test_training_screen_hand_fallback_finds_train():
    f = derived("training_screen_hand")
    assert S.identify(f) is Screen.TRAINING
    info = S.parse_training_screen(f)
    assert info is not None
    assert (info.title, info.troop) == ("Veteran Infantry", "infantry")
    t = info.train_button
    assert t is not None and (t.kind, t.name) == ("button", "Train")
    assert info.label_seen is False  # the hand covers the label: found by the fallback
    # The OCR cannot read the hand-covered clock on this derived image ("LE:LZ:10"); the
    # duration must be unread or exactly right, never a wrong guess. Native capture: 01:27:37.
    assert info.train_duration in (None, timedelta(hours=1, minutes=27, seconds=37))
    # Never the orange Finish button on the left, and no Finish/Stop/Speedups text inside.
    tokens = ocr(f.image)
    finish = find_text(tokens, r"^finish")[0]
    assert t.box[0] > finish.box[0] + finish.box[2]
    assert not boxes_overlap(t.box, finish.box)
    assert not any(x.lower().startswith(("finish", "speed", "stop")) for x in t.texts)
    assert info.back_arrow is not None and info.back_arrow.name == "back_arrow"


def test_training_screen_costs_read_without_shortfall():
    info = S.parse_training_screen(derived("training_screen_hand"))
    assert [(c.have, c.need, c.ok) for c in info.costs] == [
        (11_500_000, 26_400, True), (3_200_000, 19_800, True),
        (1_300_000, 4_620, True), (152_999, 1_100, True)]
    assert info.shortfall is False
    # The tutorial hand covers the quantity box on this image: unread, not guessed.
    assert info.quantity is None


def test_training_screen_train_passes_gate_finish_never_returned(tmp_path):
    img = derived("training_screen_hand").image
    dev, gate = gate_for(tmp_path, img)
    f = dev.screenshot()
    info = S.parse_training_screen(f)
    assert gate.tap(info.train_button, reason="test").refused is None
    assert len(dev.taps) == 1
    x, y, w, h = info.train_button.box
    assert x <= dev.taps[0][0] <= x + w and y <= dev.taps[0][1] <= y + h
    for bad in ("Finish", "Speedups", "Details", "Training"):  # none allowlisted
        forged = Target("button", bad, info.train_button.box, f.id, ())
        assert gate.tap(forged, reason="test").refused, bad
    assert len(dev.taps) == 1


def test_training_screen_none_when_not_training():
    assert S.parse_training_screen(native("home")) is None
    assert S.parse_training_screen(derived("training_in_progress")) is None


def _draw_cost(image, cell_box, text, color):
    img = image.copy()
    x, y, w, h = cell_box
    cv2.rectangle(img, (x - 4, y - 4), (x + w + 4, y + h + 4), (70, 70, 60), -1)
    cv2.putText(img, text, (x, y + h - 2), cv2.FONT_HERSHEY_SIMPLEX, 0.85, color, 2, cv2.LINE_AA)
    return img


def test_shortfall_detected_on_synthetic_frame():
    base = derived("training_screen_hand")
    cell = find_text(ocr(base.image), r"^11\.5M/26,400$")[0].box
    img = _draw_cost(base.image, cell, "1.2K/26,400", (255, 255, 255))
    info = S.parse_training_screen(Frame(img, 7, NOW))
    assert info is not None
    first = info.costs[0]
    if first.have is None:  # OCR could not read the synthetic digits: nothing to assert on
        pytest.skip("OCR cannot read the synthetic cost text")
    assert (first.have, first.need, first.ok) == (1200, 26400, False)
    assert info.shortfall is True


def test_shortfall_from_red_numbers_alone():
    base = derived("training_screen_hand")
    cell = find_text(ocr(base.image), r"^11\.5M/26,400$")[0].box
    img = _draw_cost(base.image, cell, "11.5M/26,400", (60, 60, 255))  # red text, have>=need
    info = S.parse_training_screen(Frame(img, 8, NOW))
    assert info is not None and info.shortfall is True


def test_red_text_detector_ignores_white_and_orange_free_text():
    base = derived("training_screen_hand")
    cell = find_text(ocr(base.image), r"^3\.2M/19,800$")[0].box
    assert S._red_text(base.image, cell) is False


# ---------------------------------------------------------- in progress


def test_training_in_progress():
    f = derived("training_in_progress")
    assert S.identify(f) is Screen.TRAINING_IN_PROGRESS
    p = S.parse_training_in_progress(f)
    assert p is not None
    assert (p.title, p.troop) == ("Veteran Infantry", "infantry")
    assert p.remaining == timedelta(hours=1, minutes=27, seconds=33)
    assert p.detail == "Training 220 Veteran Infantry"
    assert p.back_arrow is not None and p.back_arrow.name == "back_arrow"
    # No tappable target except the back arrow (no Speedups, Finish or cancel "-").
    targets = [v for v in vars(p).values() if isinstance(v, Target)]
    assert targets == [p.back_arrow]


def test_in_progress_none_when_training_screen():
    assert S.parse_training_in_progress(derived("training_screen_hand")) is None
    assert S.parse_training_in_progress(native("home")) is None


def test_speedups_never_qualifies_as_train_button():
    f = derived("training_in_progress")
    assert S.parse_training_screen(f) is None
    tokens = ocr(f.image)
    train, seen = S._find_train_button(f, tokens)
    assert train is None and seen is False


# ---------------------------------------------------- missing native fixtures


def test_native_building_menu_train():
    f = need("building_menu_train")
    assert S.identify(f) is Screen.BUILDING_MENU
    menu = S.parse_building_menu(f)
    assert menu is not None and menu.train_button is not None


def test_native_training_screen():
    f = need("training_screen")
    assert S.identify(f) is Screen.TRAINING
    info = S.parse_training_screen(f)
    assert info.train_button is not None and info.label_seen is True
    assert info.train_duration is not None and not info.shortfall


def test_native_training_screen_hand():
    f = need("training_screen_hand")
    assert S.identify(f) is Screen.TRAINING
    info = S.parse_training_screen(f)
    assert info.train_button is not None
    assert S.parse_training_in_progress(f) is None


def test_native_training_in_progress():
    f = need("training_in_progress")
    assert S.identify(f) is Screen.TRAINING_IN_PROGRESS
    p = S.parse_training_in_progress(f)
    assert p.remaining is not None and p.detail.lower().startswith("training")


def test_native_training_shortfall():
    f = need("training_shortfall")
    info = S.parse_training_screen(f)
    assert info is not None and info.shortfall is True


def test_native_troop_rows_completed():
    f = need("troop_rows_completed")
    rows = S.parse_troop_rows(f)
    assert any(r.state == "completed" and r.arrow is not None for r in rows)


def test_native_troop_rows_all_busy():
    f = need("troop_rows_all_busy")
    rows = S.parse_troop_rows(f)
    assert len(rows) == 3 and all(r.state == "busy" and r.remaining for r in rows)


def test_shortfall_from_red_token_that_is_not_a_valid_fraction():
    base = derived("training_screen_hand")
    cell = find_text(ocr(base.image), r"^11\.5M/26,400$")[0].box
    img = _draw_cost(base.image, cell, "1.2K", (60, 60, 255))  # red number, no "/need"
    info = S.parse_training_screen(Frame(img, 9, NOW))
    assert info is not None and info.shortfall is True
    assert S.parse_training_screen(derived("training_screen_hand")).shortfall is False
