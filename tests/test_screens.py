"""Screen identification and parser tests against the native fixtures."""
from datetime import datetime, timedelta
from pathlib import Path

import cv2
import pytest

from ksbot import screens as S
from ksbot.model import Frame, Target
from ksbot.screens import Screen
from ksbot.vision import find_text, gem_icon_in_region, ocr

FIX = Path(__file__).parent / "fixtures"
ALL = ["home", "home_panel_closed", "home_panel_open", "queue_panel_one_idle", "alliance",
       "war_rally", "auto_join_locked", "auto_join_running", "building_info_sheet",
       "war_rally_auto_joining"]
_frames: dict[str, Frame] = {}


def frame(name) -> Frame:
    if name not in _frames:
        img = cv2.imread(str(FIX / f"{name}.png"))
        assert img is not None, f"fixture {name}.png missing"
        _frames[name] = Frame(img, 100 + len(_frames), datetime(2026, 12, 3, 19, 0, 0))
    return _frames[name]


def need(name) -> Frame:
    if not (FIX / f"{name}.png").exists():
        pytest.skip(f"missing fixture tests/fixtures/{name}.png (capture it natively at 720x1280)")
    return frame(name)


@pytest.mark.parametrize("name,expected", [
    ("home", Screen.HOME),
    ("home_panel_closed", Screen.HOME),
    ("home_panel_open", Screen.HOME_PANEL_OPEN),
    ("queue_panel_one_idle", Screen.HOME_PANEL_OPEN),
    ("alliance", Screen.ALLIANCE),
    ("war_rally", Screen.WAR),
    ("auto_join_locked", Screen.AUTO_JOIN),
    ("auto_join_running", Screen.AUTO_JOIN),
    ("building_info_sheet", Screen.BUILDING_INFO),
    ("war_rally_auto_joining", Screen.WAR),  # capture carries a gate overlay over the title
])
def test_identify(name, expected):
    assert S.identify(frame(name)) is expected


@pytest.mark.parametrize("name,remaining,idle", [
    ("home_panel_open", timedelta(hours=2, minutes=29, seconds=13),
     timedelta(minutes=53, seconds=37)),
    ("queue_panel_one_idle", timedelta(hours=2, minutes=28, seconds=28),
     timedelta(minutes=52, seconds=52)),
])
def test_building_queue(name, remaining, idle):
    f = frame(name)
    rows = S.parse_building_queue(f)
    assert len(rows) == 2
    busy, idle_row = rows
    assert (busy.index, busy.state, busy.remaining, busy.idle_window) == (0, "busy", remaining, None)
    assert "Embassy" in busy.label
    assert (idle_row.index, idle_row.state, idle_row.remaining) == (1, "idle", None)
    assert idle_row.idle_window == idle
    assert "Building Queue 2" in idle_row.label
    for row, y in ((busy, 378), (idle_row, 450)):
        a = row.arrow
        assert a is not None and (a.kind, a.name, a.frame_id) == ("nav", "queue_arrow", f.id)
        assert abs(a.center[0] - 405) <= 4 and abs(a.center[1] - y) <= 5
        assert a.texts == ()


def test_other_sections_reuse_row_parser():
    rows = S.parse_section(frame("home_panel_open"), (r"troopstraining$", (r"techresearch$",)))
    assert [r.state for r in rows] == ["idle", "busy", "busy"]
    assert rows[1].remaining == timedelta(minutes=35, seconds=45)
    tech = S.parse_section(frame("home_panel_open"), (r"techresearch$", ()))
    assert [r.state for r in tech] == ["idle"]


def test_building_queue_empty_when_panel_closed():
    assert S.parse_building_queue(frame("home")) == []


def test_auto_join_locked():
    info = S.parse_auto_join(frame("auto_join_locked"))
    assert info.state == "locked" and info.remaining is None and info.position == "Locked"
    btn = info.rearm_button
    assert btn is not None and (btn.kind, btn.name) == ("button", "Enable")
    assert btn.frame_id == frame("auto_join_locked").id and btn.texts == ("Enable",)
    assert info.close_x is not None and info.close_x.name == "dialog_close_x"
    assert btn.box[0] > 320  # Stop (left button) is not in the body


def test_auto_join_running():
    info = S.parse_auto_join(frame("auto_join_running"))
    assert info.state == "running"
    assert info.remaining == timedelta(hours=7, minutes=59, seconds=48)
    assert info.position.replace(" ", "") == "No.19"
    assert info.rearm_button is not None and info.rearm_button.name == "Restart"
    assert info.rearm_button.texts == ("Restart",)


def test_auto_join_unknown_on_other_screen():
    info = S.parse_auto_join(frame("home"))
    assert info.state == "unknown" and info.rearm_button is None


def test_nav_finders():
    f = frame("home")
    tab = S.find_panel_open_tab(f)
    assert tab and tab.name == "panel_open_tab" and abs(tab.center[0] - 15) <= 3
    assert abs(tab.center[1] - 550) <= 10
    assert S.find_panel_close_tab(f) is None
    night = S.find_panel_open_tab(frame("home_panel_closed"))
    assert night and night.box == tab.box
    nav = S.find_nav_alliance(f)
    assert nav and nav.name == "nav_alliance" and 480 <= nav.center[0] <= 590
    assert nav.center[1] > 1220

    o = frame("home_panel_open")
    close = S.find_panel_close_tab(o)
    assert close and close.name == "panel_close_tab" and abs(close.center[0] - 463) <= 5
    assert S.find_panel_open_tab(o) is None
    town = S.find_town_tab(o)
    assert town and town.name == "panel_town_tab" and town.texts == ("Town",)

    war = S.find_war_tile(frame("alliance"))
    assert war and war.name == "alliance_war_tile" and war.center[1] < 740 and war.center[0] < 360
    assert S.find_war_tile(frame("home")) is None

    w = frame("war_rally")
    rally = S.find_rally_tab(w)
    assert rally and rally.name == "war_rally_tab" and rally.center[1] < 170
    aj = S.find_auto_join_button(w)
    assert aj and aj.name == "auto_join_button" and aj.center[1] > 1200
    assert S.find_auto_join_button(frame("auto_join_running")) is None  # dialog title != button
    assert S.find_back_arrow(w) and S.find_back_arrow(frame("alliance"))
    assert S.find_back_arrow(frame("home")) is None
    assert S.find_dialog_close_x(frame("auto_join_locked")).name == "dialog_close_x"
    assert S.find_dialog_close_x(frame("home")) is None


FINDERS = [S.find_panel_open_tab, S.find_panel_close_tab, S.find_town_tab, S.find_nav_alliance,
           S.find_war_tile, S.find_rally_tab, S.find_auto_join_button, S.find_back_arrow,
           S.find_dialog_close_x]


def _all_targets(f: Frame) -> list[Target]:
    found = [t for fn in FINDERS if (t := fn(f))]
    found += [r.arrow for r in S.parse_building_queue(f) if r.arrow]
    aj = S.parse_auto_join(f)
    found += [t for t in (aj.rearm_button, aj.close_x) if t]
    up = S.parse_upgrade_screen(f)
    if up:
        found += [t for t in (up.upgrade_button, up.close_x) if t]
    info = S.parse_building_info(f)
    if info and info.upgrade_button:
        found.append(info.upgrade_button)
    gm = S.parse_get_more(f)
    if gm:
        found += [t for t in (gm.replenish_all, gm.close_x, *(i.use_button for i in gm.items)) if t]
    return found


@pytest.mark.parametrize("name", ALL)
def test_no_stop_or_finish_target_and_all_pass_gem_guard(name):
    f = frame(name)
    for t in _all_targets(f):
        assert t.frame_id == f.id
        blob = " ".join((t.name, *t.texts)).lower()
        assert "stop" not in blob and "finish" not in blob, t
        assert gem_icon_in_region(f.image, t.box) is False, t


def test_upgrade_and_get_more_absent_on_other_screens():
    for name in ALL:
        assert S.parse_upgrade_screen(frame(name)) is None
        assert S.parse_get_more(frame(name)) is None


# ---- fixtures not captured yet (tests skip with a clear message) -----------------------

def test_upgrade_screen():
    f = need("upgrade_screen")
    assert S.identify(f) is Screen.UPGRADE
    info = S.parse_upgrade_screen(f)
    assert info is not None and info.title
    assert info.upgrade_button is not None and info.upgrade_button.name == "Upgrade"
    assert info.upgrade_button.kind == "button" and info.upgrade_button.frame_id == f.id
    assert info.upgrade_duration is not None and info.upgrade_duration > timedelta(0)
    assert info.finish_seen is True
    # The native capture is a bottom sheet with no close X (BACK closes it); the dialog variant
    # with an X exists too, so close_x is optional here.
    assert info.requirements and all(r.ok for r in info.requirements)
    tokens = ocr(f.image)
    finish = find_text(tokens, r"^finish")[0]
    from ksbot.vision import button_body
    assert gem_icon_in_region(f.image, button_body(f.image, finish.box)) is True
    assert gem_icon_in_region(f.image, info.upgrade_button.box) is False
    assert not any(t.name == "Finish" for t in _all_targets(f))


def test_get_more_dialog():
    f = need("get_more_dialog")
    assert S.identify(f) is Screen.GET_MORE
    info = S.parse_get_more(f)
    assert info is not None and info.resource
    assert info.have is not None and info.need is not None and info.have < info.need
    assert info.replenish_all is not None and info.replenish_all.name == "Replenish All"
    assert info.items and all(i.use_button and i.use_button.name == "Use" for i in info.items)
    assert info.close_x is not None
    for t in _all_targets(f):
        assert gem_icon_in_region(f.image, t.box) is False


def test_queue_both_busy():
    rows = S.parse_building_queue(need("queue_both_busy"))
    assert len(rows) >= 2 and all(r.state == "busy" and r.remaining for r in rows[:2])


def test_queue_both_idle():
    rows = S.parse_building_queue(need("queue_both_idle"))
    assert len(rows) >= 1 and all(r.state == "idle" for r in rows[:2])
    assert all(r.arrow is not None for r in rows[:2])


def test_queue_locked_row_is_unknown_not_idle():
    rows = S.parse_building_queue(need("queue_locked"))
    assert any(r.state == "unknown" for r in rows)
    assert all(r.arrow is None for r in rows if r.state == "unknown")


def test_prerequisite_blocked():
    f = need("prerequisite_blocked")
    info = S.parse_upgrade_screen(f)
    assert info is not None and any(not r.ok for r in info.requirements)


def test_disconnected():
    assert S.identify(need("disconnected")) is Screen.DISCONNECTED


# ---- building info sheet (real capture: arrow -> camera scrolls, sheet at the bottom) ----

def test_building_info_sheet_upgrade_button():
    f = frame("building_info_sheet")
    info = S.parse_building_info(f)
    assert info is not None and "Defense Tower" in info.title
    b = info.upgrade_button
    assert b is not None and (b.kind, b.name, b.frame_id) == ("button", "Upgrade", f.id)
    x, y, w, h = b.box
    assert x <= 610 <= x + w and y <= 628 <= y + h
    assert b.texts == ("Upgrade",)  # not the Equipped button below it
    assert gem_icon_in_region(f.image, b.box) is False
    # no other button (Equipped, ...) is offered
    assert [t.name for t in _all_targets(f) if t.kind == "button"] == ["Upgrade"]


def test_building_info_not_detected_elsewhere():
    for name in ALL:
        if name != "building_info_sheet":
            assert S.parse_building_info(frame(name)) is None
            assert S.identify(frame(name)) is not Screen.BUILDING_INFO


def _variant(title: str, cover_equipped: bool):
    """Same sheet with another building title (and optionally no Equipped button)."""
    img = frame("building_info_sheet").image.copy()
    img[605:655, 15:340] = img[670:720, 440:495].mean(axis=(0, 1))  # sheet header colour
    cv2.putText(img, title, (24, 645), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (255, 255, 255), 3)
    if cover_equipped:
        img[705:815, 515:705] = img[690:700, 515:705].mean(axis=(0, 1))
    return Frame(img, 900, datetime(2026, 12, 3, 19, 0, 0))


@pytest.mark.parametrize("title,cover", [("Barracks Lv. 12", True), ("Embassy Lv.30", False)])
def test_building_info_tolerates_other_titles_and_buttons(title, cover):
    f = _variant(title, cover)
    assert S.identify(f) is Screen.BUILDING_INFO
    info = S.parse_building_info(f)
    assert info is not None and info.upgrade_button is not None
    assert info.upgrade_button.name == "Upgrade"


def test_sheet_without_lv_title_or_upgrade_button_is_unknown():
    img = frame("building_info_sheet").image.copy()
    img[605:655, 15:340] = img[670:720, 440:495].mean(axis=(0, 1))  # erase "Defense Tower Lv. 9"
    assert S.identify(Frame(img, 901, datetime.now())) is Screen.UNKNOWN
    img = frame("building_info_sheet").image.copy()
    img[600:660, 520:700] = img[670:720, 440:495].mean(axis=(0, 1))  # erase the Upgrade button
    f = Frame(img, 902, datetime.now())
    assert S.identify(f) is Screen.UNKNOWN and S.parse_building_info(f) is None


# ---- War screen Auto-Join button states ------------------------------------------------

def test_war_auto_join_running_reads_time_above_button():
    f = frame("war_rally_auto_joining")
    war = S.parse_war_auto_join(f)
    assert war.state == "running"
    assert war.remaining == timedelta(hours=7, minutes=22, seconds=22)
    assert war.button is not None and war.button.name == "auto_join_button"
    assert war.button.center[1] > 1200
    assert S.find_auto_join_button(f) == war.button
    assert gem_icon_in_region(f.image, war.button.box) is False


def test_war_auto_join_off_and_not_applicable():
    off = S.parse_war_auto_join(frame("war_rally"))
    assert (off.state, off.remaining) == ("off", None) and off.button is not None
    none = S.parse_war_auto_join(frame("home"))
    assert (none.state, none.remaining, none.button) == ("unknown", None, None)
