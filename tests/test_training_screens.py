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
    on_disk = {p.stem for p in FIX.glob("*.png") if not p.stem.startswith("tech_")}  # see test_tech_native.py
    new = {"world_map", "world_map_annotated", "training_screen_hand_native",
           "training_screen_hand_native_b", "building_menu_native_annotated",
           "training_screen_hand_native_c", "building_info_sheet_hand_mill",
           "upgrade_screen_hand_mill_native", "panel_troops_completed_native",
           "panel_tab_pond_background", "house_sheet_furniture_native",
           "house_sheet_furniture_20pct_native",
           "building_menu_infirmary_hand_native", "disconnected_logged_in_elsewhere",
           "building_bubble_stable_after_arrow_native", "building_bubble_barracks_after_tick_native"}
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


# ------------------------------------------- REAL native training screen (live capture)
# training_screen_hand_native.png: Veteran Archer, quantity at max, tutorial hand over the
# Train label; the orange Finish (gem price 1,169, FORBIDDEN) left, teal Train right.
# training_screen_hand_native_b.png: the same screen a moment later (hand elsewhere), carrying
# the gate's red REFUSED overlay text in the top-left corner.

FINISH_BOX = (66, 1070, 285, 80)
TRAIN_BUTTON = (370, 1070, 285, 80)  # the real teal button, measured on the capture
NATIVE = ["training_screen_hand_native", "training_screen_hand_native_b"]


def _inside_rect(inner, outer, slack=6):
    ix, iy, iw, ih = inner
    ox, oy, ow, oh = outer
    return ix >= ox - slack and iy >= oy - slack and ix + iw <= ox + ow + slack \
        and iy + ih <= oy + oh + slack


@pytest.mark.parametrize("name", NATIVE)
def test_native_training_screen_parses_with_hand_over_label(name):
    f = native(name)
    assert S.identify(f) is Screen.TRAINING
    info = S.parse_training_screen(f)
    assert info is not None
    assert (info.title.replace(" ", ""), info.troop) == ("VeteranArcher", "archer")
    assert info.shortfall is False and len(info.costs) == 4 and all(c.ok for c in info.costs)
    assert info.quantity not in (None, 0)
    t = info.train_button
    assert t is not None and (t.kind, t.name, t.frame_id) == ("button", "Train", f.id)
    assert _inside_rect(t.box, TRAIN_BUTTON)
    assert not boxes_overlap(t.box, FINISH_BOX) and t.box[0] > FINISH_BOX[0] + FINISH_BOX[2]
    assert info.train_duration == timedelta(hours=1, minutes=27, seconds=37)
    assert info.label_seen is False  # "Train" is hidden by the hand: found by colour + clock
    from ksbot.tasks.troop_training import TroopTrainingTask
    assert TroopTrainingTask._training_problem("archer", info) is None
    assert "training screen is for archer" in TroopTrainingTask._training_problem("infantry", info)


def test_native_training_screen_gate_accepts_train_never_finish(tmp_path):
    dev, gate = gate_for(tmp_path, native("training_screen_hand_native").image)
    f = dev.screenshot()
    info = S.parse_training_screen(f)
    assert gate.tap(info.train_button, reason="test").refused is None
    x, y, w, h = info.train_button.box
    assert len(dev.taps) == 1 and x <= dev.taps[0][0] <= x + w and y <= dev.taps[0][1] <= y + h
    assert not boxes_overlap((dev.taps[0][0], dev.taps[0][1], 1, 1), FINISH_BOX)
    # No target the parser returns is anything but Train / the back arrow.
    assert {v.name for v in vars(info).values() if isinstance(v, Target)} <= {"Train", "back_arrow"}
    for bad in ("Finish", "Speedups", "Details", "Training"):
        forged = Target("button", bad, FINISH_BOX, f.id, ())
        assert gate.tap(forged, reason="test").refused, bad
    assert gate.tap(Target("button", "Train", FINISH_BOX, f.id, ("Finish", "1,169")),
                    reason="test").refused  # even mislabelled, the Finish box is refused (gem)
    assert len(dev.taps) == 1


def test_native_gem_detector_fires_on_finish_not_on_train():
    img = native("training_screen_hand_native").image
    assert gem_icon_in_region(img, FINISH_BOX) is True
    assert gem_icon_in_region(img, TRAIN_BUTTON) is False
    assert gem_icon_in_region(img, S.parse_training_screen(native("training_screen_hand_native"))
                              .train_button.box) is False


def test_native_back_arrow_on_blue_background_is_not_a_gem():
    f = native("training_screen_hand_native")
    arrow = S.find_back_arrow(f)
    assert arrow is not None and arrow.name == "back_arrow"
    assert gem_icon_in_region(f.image, arrow.box) is False


def test_back_arrow_gem_guard_still_fires_for_a_gem_on_the_blue_background():
    img = native("training_screen_hand_native").image.copy()
    gem = img[1105:1140, 158:196].copy()  # the gem icon of the Finish price
    img[20:55, 40:78] = gem
    assert gem_icon_in_region(img, (7, 13, 72, 54)) is True


def test_flat_blue_plateau_alone_is_not_a_gem():
    import numpy as np
    img = np.full((300, 300, 3), (180, 140, 90), np.uint8)  # flat blue (BGR), H ~ 105
    assert gem_icon_in_region(img, (50, 50, 100, 100)) is False


def _train_frame(img, fid=11):
    return Frame(img, fid, NOW)


def _native_img():
    return native("training_screen_hand_native").image.copy()


def test_no_train_button_when_the_teal_button_is_a_gem_price_button():
    img = _native_img()
    img[1070:1150, 370:655] = (40, 150, 240)  # recolour the button orange (BGR) like Finish
    gem = img[1105:1140, 158:196].copy()
    img[1100:1135, 400:438] = gem
    assert S.parse_training_screen(_train_frame(img)).train_button is None


def test_no_train_button_when_teal_body_holds_a_gem():
    img = _native_img()
    img[1090:1125, 380:418] = img[1105:1140, 158:196]  # gem icon pasted onto the teal button
    assert S.parse_training_screen(_train_frame(img)).train_button is None


def test_no_train_button_when_finish_is_alone_or_right_button_is_missing():
    img = _native_img()
    img[1060:1160, 360:665] = img[1160:1180, 300:310].mean(axis=(0, 1)).astype("uint8")  # wipe it
    assert S.parse_training_screen(_train_frame(img)).train_button is None


def test_no_train_button_without_any_text_evidence():
    img = _native_img()
    body = img[1075:1145, 375:650]
    body[:] = img[1141, 380]  # flatten the button: no clock, no label
    assert S.parse_training_screen(_train_frame(img)).train_button is None


def test_no_train_button_when_a_forbidden_word_is_in_the_body():
    img = _native_img()
    cv2.putText(img, "Buy", (395, 1100), cv2.FONT_HERSHEY_SIMPLEX, 1.1, (255, 255, 255), 3,
                cv2.LINE_AA)
    info = S.parse_training_screen(_train_frame(img))
    assert info is None or info.train_button is None


def test_train_accepted_with_only_a_partial_label_or_only_the_time():
    base = _native_img()
    only_label = base.copy()
    only_label[1105:1145, 440:640] = base[1141, 380]  # paint the clock/time out, "Tr" stays
    info = S.parse_training_screen(_train_frame(only_label))
    assert info.train_button is not None and info.train_duration is None
    only_time = base.copy()
    only_time[1075:1104, 440:560] = base[1141, 380]  # paint "Tr" out, the time stays
    info = S.parse_training_screen(_train_frame(only_time))
    assert info.train_button is not None
    assert info.train_duration == timedelta(hours=1, minutes=27, seconds=37)


@pytest.mark.parametrize("text,ok", [("Tr", True), ("Trai", True), ("Train", True), ("tra", True),
                                     ("T", False), ("Finish", False), ("Trap", False), ("", False)])
def test_label_fragment_pattern(text, ok):
    assert bool(S._LABEL_FRAGMENT.match(text)) is ok


def test_native_red_cost_is_a_shortfall_and_blocks_the_task_check():
    base = native("training_screen_hand_native")
    cell = find_text(ocr(base.image), r"^11\.7M/16,500$")[0].box
    img = _draw_cost(base.image, cell, "11.7M/16,500", (60, 60, 255))
    info = S.parse_training_screen(Frame(img, 12, NOW))
    from ksbot.tasks.troop_training import TroopTrainingTask
    assert info.shortfall is True
    assert "shortfall" in TroopTrainingTask._training_problem("archer", info)


def test_quantity_zero_and_missing_costs_refuse():
    import dataclasses
    from ksbot.tasks.troop_training import TroopTrainingTask
    info = S.parse_training_screen(native("training_screen_hand_native"))
    assert "quantity is 0" in TroopTrainingTask._training_problem(
        "archer", dataclasses.replace(info, quantity=0))
    assert TroopTrainingTask._training_problem("archer", dataclasses.replace(info, costs=[]))
    assert "Train button" in TroopTrainingTask._training_problem(
        "archer", dataclasses.replace(info, train_button=None))


def test_native_menu_screenshot_finds_the_train_hex():
    f = native("building_menu_native_annotated")
    assert S.identify(f) is Screen.BUILDING_MENU
    menu = S.parse_building_menu(f)
    assert menu.title.lower() == "range"
    t = menu.train_button
    assert t is not None and t.name == "Train"
    assert _inside_rect(t.box, (430, 680, 110, 110))  # the hex, right of Upgrade


# ------------------------- hand hides BOTH the "Train" label and the time digits (native _c)


def test_native_c_train_found_by_clock_and_layout_only(tmp_path):
    f = native("training_screen_hand_native_c")
    assert S.identify(f) is Screen.TRAINING
    info = S.parse_training_screen(f)
    t = info.train_button
    assert t is not None and (t.kind, t.name, t.frame_id) == ("button", "Train", f.id)
    assert _inside_rect(t.box, TRAIN_BUTTON)
    assert not boxes_overlap(t.box, FINISH_BOX) and t.box[0] > FINISH_BOX[0] + FINISH_BOX[2]
    assert info.train_duration is None and info.label_seen is False
    assert info.shortfall is False and len(info.costs) == 4 and info.quantity not in (None, 0)
    from ksbot.tasks.troop_training import TroopTrainingTask
    assert TroopTrainingTask._training_problem("archer", info) is None  # duration None is fine
    dev, gate = gate_for(tmp_path, f.image)
    fr = dev.screenshot()
    info = S.parse_training_screen(fr)
    assert gate.tap(info.train_button, reason="test").refused is None
    px, py = dev.taps[0]
    x, y, w, h = info.train_button.box
    assert x <= px <= x + w and y <= py <= y + h
    assert not boxes_overlap((px, py, 1, 1), FINISH_BOX)
    assert gate.tap(Target("button", "Train", FINISH_BOX, fr.id, ()), reason="test").refused


def test_clock_icon_is_required_when_no_text_is_readable():
    img = native("training_screen_hand_native_c").image.copy()
    img[1105:1145, 440:480] = img[1141, 380]  # paint the clock out: nothing left as evidence
    info = S.parse_training_screen(_train_frame(img))
    assert info.train_button is None


def test_clock_detector_ignores_plain_teal_and_gem_price_buttons():
    img = native("training_screen_hand_native_c").image
    assert S._clock_icon(img, (370, 1070, 285, 80)) is True
    assert S._clock_icon(img, (66, 1070, 285, 80)) is False  # Finish: orange body, no ring
    flat = img.copy()
    flat[1075:1145, 375:650] = img[1141, 380]
    assert S._clock_icon(flat, (370, 1070, 285, 80)) is False


def test_c_variant_still_refuses_gem_on_button_and_red_costs():
    base = native("training_screen_hand_native_c").image
    img = base.copy()
    img[1090:1125, 480:518] = native("training_screen_hand_native").image[1105:1140, 158:196]
    assert S.parse_training_screen(_train_frame(img)).train_button is None
    cell = find_text(ocr(base), r"^11\.8M/16,500$")[0].box
    red = _draw_cost(base, cell, "11.8M/16,500", (60, 60, 255))
    assert S.parse_training_screen(Frame(red, 13, NOW)).shortfall is True


def test_c_variant_with_speedups_state_is_not_a_train_screen():
    f = derived("training_in_progress")
    assert S.parse_training_screen(f) is None
    assert S._find_train_button(f, ocr(f.image)) == (None, False)


# ------------------------------------- building info sheet: header teal button, hand over it

MILL_UPGRADE = (527, 512, 168, 44)  # the teal header button measured on the capture
MILL_GREY_UPGRADE = (526, 622, 170, 88)  # grey Workbench Upgrade (145.7K/480): NEVER tap
TOWER_UPGRADE = (527, 601, 168, 56)


def test_building_info_mill_identified_and_header_button_returned(tmp_path):
    f = native("building_info_sheet_hand_mill")
    assert S.identify(f) is Screen.BUILDING_INFO
    info = S.parse_building_info(f)
    assert info is not None and "Mill" in info.title
    t = info.upgrade_button
    assert t is not None and (t.kind, t.name, t.frame_id) == ("button", "Upgrade", f.id)
    assert _inside_rect(t.box, MILL_UPGRADE, slack=8)
    assert not boxes_overlap(t.box, MILL_GREY_UPGRADE)
    dev, gate = gate_for(tmp_path, f.image)
    fr = dev.screenshot()
    t = S.parse_building_info(fr).upgrade_button
    assert gate.tap(t, reason="test").refused is None
    px, py = dev.taps[0]
    assert _inside_rect((px, py, 1, 1), MILL_UPGRADE, slack=0)
    assert abs(py - 650) > 60  # far from the grey Workbench button


def test_building_info_grey_workbench_upgrade_is_never_returned():
    f = native("building_info_sheet_hand_mill")
    t = S.parse_building_info(f).upgrade_button
    assert t.box[1] + t.box[3] < 600 and t.center[1] < 580
    # Hide the teal header button entirely: nothing may be returned (the grey one is no fallback).
    img = f.image.copy()
    img[500:565, 440:720] = img[570, 300]
    f2 = Frame(img, 21, NOW)
    info = S.parse_building_info(f2)
    assert info is None or info.upgrade_button is None
    assert S.identify(f2) is not Screen.BUILDING_INFO


def test_building_info_defense_tower_still_works(tmp_path):
    f = native("building_info_sheet")
    assert S.identify(f) is Screen.BUILDING_INFO
    info = S.parse_building_info(f)
    assert "Defense Tower" in info.title
    assert _inside_rect(info.upgrade_button.box, TOWER_UPGRADE, slack=8)
    dev, gate = gate_for(tmp_path, f.image)
    t = S.parse_building_info(dev.screenshot()).upgrade_button
    assert gate.tap(t, reason="test").refused is None
    assert not boxes_overlap((dev.taps[0][0], dev.taps[0][1], 1, 1), (518, 710, 186, 98))  # Equipped


def test_building_info_header_ignores_a_teal_button_further_down():
    img = native("building_info_sheet_hand_mill").image.copy()
    img[500:565, 440:720] = img[570, 300]  # remove the header button
    img[620:670, 527:695] = (170, 190, 20)  # teal (BGR) button in the body, not in the header row
    assert S.parse_building_info(Frame(img, 22, NOW)) is None or         S.parse_building_info(Frame(img, 22, NOW)).upgrade_button is None


# ------------------------- upgrade requirements screen, hand over the "Upgrade" label

UP_FINISH = (30, 1165, 322, 86)
UP_BUTTON = (368, 1165, 324, 86)


def test_upgrade_screen_hand_mill_button_found_by_colour(tmp_path):
    f = native("upgrade_screen_hand_mill_native")
    assert S.identify(f) is Screen.UPGRADE
    info = S.parse_upgrade_screen(f)
    t = info.upgrade_button
    assert t is not None and (t.kind, t.name, t.frame_id) == ("button", "Upgrade", f.id)
    assert _inside_rect(t.box, UP_BUTTON) and not boxes_overlap(t.box, UP_FINISH)
    assert info.upgrade_duration == timedelta(minutes=12, seconds=33)
    dev, gate = gate_for(tmp_path, f.image)
    fr = dev.screenshot()
    t = S.parse_upgrade_screen(fr).upgrade_button
    assert gate.tap(t, reason="test").refused is None
    px, py = dev.taps[0]
    assert _inside_rect((px, py, 1, 1), UP_BUTTON, slack=0)
    assert not boxes_overlap((px, py, 1, 1), UP_FINISH)
    assert {v.name for v in vars(S.parse_upgrade_screen(fr)).values()
            if isinstance(v, Target)} <= {"Upgrade", "dialog_close_x"}
    assert gate.tap(Target("button", "Upgrade", UP_FINISH, fr.id, ()), reason="test").refused


def test_upgrade_screen_older_fixture_unchanged():
    info = S.parse_upgrade_screen(native("upgrade_screen"))
    assert info.upgrade_button is not None and _inside_rect(info.upgrade_button.box, UP_BUTTON)
    assert info.upgrade_duration is not None


def test_upgrade_fallback_refused_on_shortfall_gem_or_no_evidence():
    base = native("upgrade_screen_hand_mill_native").image
    img = base.copy()
    img[845:892, 90:300] = img[900, 300]  # iron row background
    img[845:892, 465:525] = img[900, 300]  # its tick
    cv2.putText(img, "1.16K/5.7K", (96, 882), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (60, 60, 255), 2)
    info = S.parse_upgrade_screen(Frame(img, 31, NOW))
    assert info.upgrade_button is None
    gem = base.copy()
    gem[1190:1225, 400:438] = base[1205:1240, 160:198]  # Finish gem pasted on the teal body
    assert S.parse_upgrade_screen(Frame(gem, 32, NOW)).upgrade_button is None
    flat = base.copy()
    flat[1172:1245, 375:685] = base[1243, 380]  # no clock, no text
    assert S.parse_upgrade_screen(Frame(flat, 33, NOW)).upgrade_button is None


def test_upgrade_fallback_never_picks_finish_when_teal_is_gone():
    img = native("upgrade_screen_hand_mill_native").image.copy()
    img[1160:1255, 360:700] = img[1100, 20]  # wipe the teal button
    assert S.parse_upgrade_screen(Frame(img, 34, NOW)).upgrade_button is None


# ---------------------------- floating Details / Upgrade / Heal menu (Infirmary, hand on Upgrade)

INFIRMARY = "building_menu_infirmary_hand_native"
DETAILS_BOX, HEAL_BOX = (190, 690, 90, 130), (445, 690, 90, 130)


def test_infirmary_menu_recognised_and_upgrade_hex_returned(tmp_path):
    f = native(INFIRMARY)
    assert S.identify(f) is Screen.BUILDING_MENU
    t = S.parse_upgrade_hex(f)
    assert t is not None and (t.kind, t.name, t.frame_id) == ("nav", "menu_upgrade_hex", f.id)
    assert _inside_rect(t.box, (310, 715, 100, 85), slack=4)
    assert not boxes_overlap(t.box, DETAILS_BOX) and not boxes_overlap(t.box, HEAL_BOX)
    assert gem_icon_in_region(f.image, t.box) is False
    dev, gate = gate_for(tmp_path, f.image)
    t = S.parse_upgrade_hex(dev.screenshot())
    assert gate.tap(t, reason="test").refused is None
    px, py = dev.taps[0]
    x, y, w, h = t.box
    assert x <= px <= x + w and y <= py <= y + h
    assert S.parse_training_screen(f) is None


def test_infirmary_menu_is_not_a_train_menu_target_and_other_screens_have_no_hex():
    assert S.parse_building_menu(native(INFIRMARY)) is None or         S.parse_building_menu(native(INFIRMARY)).train_button is None
    for name in ("home", "building_info_sheet", "upgrade_screen"):
        assert S.parse_upgrade_hex(native(name)) is None
    assert S.identify(native("building_info_sheet")) is Screen.BUILDING_INFO
