import logging
import random
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from ksbot import screens
from ksbot.config import config_from_dict
from ksbot.device import FakeDevice, TapGate
from ksbot.model import Frame, Target
from ksbot.safety import Budget
from ksbot.screens import BuildingInfo, GetMoreInfo, QueueRow, Screen, UpgradeInfo
from ksbot.state import State
from ksbot.tasks.base import Context
from ksbot.tasks.construction import ConstructionTask

T0 = datetime(2026, 12, 3, 12, 0, 0, tzinfo=timezone(timedelta(hours=10)))
FALLBACK = timedelta(minutes=30)


def blank(mark=0):
    img = np.zeros((1280, 720, 3), np.uint8)
    img[0, 0, 0] = mark
    return img


def make(tmp_path, frames, *, live=True, cfg=None, state=None):
    config = config_from_dict(cfg or {}, root=tmp_path)
    dev = FakeDevice(frames, advance_on_tap=True)
    gate = TapGate(dev, live=live, stop_file=tmp_path / "STOP", budget=Budget(100, 1000),
                   gem_check=lambda img, box: False, shots_dir=tmp_path / "shots",
                   rng=random.Random(1))
    ctx = Context(device=dev, gate=gate, config=config, state=state or State(),
                  log=logging.getLogger("test"), live=live, now=lambda: T0, sleep=lambda s: None,
                  rng=random.Random(2))
    return ConstructionTask(config), ctx, dev


def inside(point, box):
    x, y, w, h = box
    return x <= point[0] <= x + w and y <= point[1] <= y + h


def fx(fixtures_dir, *names):
    return [fixtures_dir / f"{n}.png" for n in names]


def load(fixtures_dir, name):
    import cv2
    return Frame(cv2.imread(str(fixtures_dir / f"{name}.png")), 0, T0)


# ------------------------------------------------------------------ next_due / state
def test_next_due_unknown_is_none():
    task = ConstructionTask(config_from_dict({}))
    s = State()
    s.task("construction").last_run = T0  # has run before, nothing recorded
    assert task.next_due(s, T0) is None


def test_next_due_earliest_end_time():
    task = ConstructionTask(config_from_dict({}))
    s = State()
    s.task("construction").last_run = T0
    s.queue_end = {"0": T0 + timedelta(hours=2), "1": T0 + timedelta(minutes=40)}
    assert task.next_due(s, T0) == T0 + timedelta(minutes=40)


def test_never_run_is_due_now_even_with_recorded_end_times():
    # Regression: an observe-only run records end times but not idle slots; that must not
    # postpone the first real look at the panel (an idle queue was left unfilled).
    task = ConstructionTask(config_from_dict({}))
    s = State()
    s.queue_end = {"0": T0 + timedelta(hours=2)}
    assert task.next_due(s, T0) == T0


def test_next_due_idle_queue_uses_fallback_not_hammering():
    task = ConstructionTask(config_from_dict({}))
    s = State()
    s.queue_idle = ["1"]
    assert task.next_due(s, T0) == T0  # never run: now
    s.task("construction").last_run = T0
    assert task.next_due(s, T0 + timedelta(minutes=5)) == T0 + FALLBACK
    s.queue_end["0"] = T0 + timedelta(minutes=10)
    assert task.next_due(s, T0) == T0 + timedelta(minutes=10)


def test_queue_idle_round_trips(tmp_path):
    s = State()
    s.queue_idle = ["1"]
    s.save(tmp_path / "s.json")
    assert State.load(tmp_path / "s.json").queue_idle == ["1"]
    assert State.from_dict({}).queue_idle == []  # old state files still load


# ------------------------------------------------------------------ (i) real fixtures, live-fake
def test_real_fixtures_reads_panel_taps_idle_row_arrow_then_aborts_safely(tmp_path, fixtures_dir):
    task, ctx, dev = make(tmp_path, fx(fixtures_dir, "home", "home_panel_open") + [blank()])
    result = task.run(ctx)
    st = ctx.state
    assert abs(st.queue_end["0"] - (T0 + timedelta(hours=2, minutes=29, seconds=13))) < timedelta(seconds=1)
    assert "1" not in st.queue_end
    assert abs(st.queue_idle_expiry - (T0 + timedelta(minutes=53, seconds=37))) < timedelta(seconds=1)
    # exactly: panel tab, then the idle row's arrow (row 1, y ~ 450), nothing else
    assert len(dev.taps) == 2
    assert inside(dev.taps[0], (0, 500, 32, 100))
    assert inside(dev.taps[1], (382, 426, 46, 50)) and 430 <= dev.taps[1][1] <= 470
    assert not inside(dev.taps[1], (382, 353, 46, 50))  # not row 0's arrow
    assert result.status == "aborted"  # the Upgrade screen never appeared
    assert dev.backs <= 3


def test_real_fixtures_dry_run_stops_without_any_tap(tmp_path, fixtures_dir):
    task, ctx, dev = make(tmp_path, fx(fixtures_dir, "home", "home_panel_open", "home"), live=False)
    result = task.run(ctx)
    assert result.status == "dry_run_stopped" and result.next_due is None
    assert "panel_open_tab" in result.notes
    assert dev.taps == [] and dev.backs == 0


def test_dry_run_with_panel_open_records_times_and_names_next_tap(tmp_path, fixtures_dir):
    task, ctx, dev = make(tmp_path, fx(fixtures_dir, "home_panel_open"), live=False)
    result = task.run(ctx)
    assert result.status == "dry_run_stopped"
    assert "queue_arrow" in result.notes and "row 1" in result.notes
    assert abs(ctx.state.queue_end["0"] - (T0 + timedelta(hours=2, minutes=29, seconds=13))) < timedelta(seconds=1)
    assert dev.taps == []


# ------------------------------------------------------------------ (iii) synthetic flows
HOME, PANEL_IDLE, PANEL_BUSY, UPGRADE, GET_MORE, GET_MORE_SHORT, UNKNOWN = 10, 20, 21, 30, 40, 41, 50
SCREEN_BY_MARK = {
    10: Screen.HOME, 11: Screen.HOME, 12: Screen.HOME,
    20: Screen.HOME_PANEL_OPEN, 21: Screen.HOME_PANEL_OPEN, 22: Screen.HOME_PANEL_OPEN,
    30: Screen.UPGRADE, 31: Screen.UPGRADE, 32: Screen.UPGRADE,
    40: Screen.GET_MORE, 41: Screen.GET_MORE, 50: Screen.UNKNOWN, 60: Screen.BUILDING_INFO,
}
DURATION = timedelta(hours=1)


def mark(frame):
    return int(frame.image[0, 0, 0])


def nav(frame, name, box):
    return Target("nav", name, box, frame.id)


def install_fake_screens(monkeypatch, *, upgrade_button=None):
    monkeypatch.setattr(screens, "identify", lambda f: SCREEN_BY_MARK[mark(f)])

    def rows(f):
        busy = mark(f) == PANEL_BUSY
        return [
            QueueRow(0, "busy", "Embassy Upgrading", timedelta(hours=2), None,
                     nav(f, "queue_arrow", (382, 353, 46, 50))),
            QueueRow(1, "busy" if busy else "idle", "Building Queue 2",
                     timedelta(minutes=59) if busy else None,
                     None if busy else timedelta(minutes=50),
                     nav(f, "queue_arrow", (382, 426, 46, 50))),
        ]

    def upgrade(f):
        button = upgrade_button(f) if upgrade_button else Target(
            "button", "Upgrade", (200, 600, 200, 80), f.id, ("Upgrade",))
        return UpgradeInfo("Barracks", [], button, DURATION, True, nav(f, "dialog_close_x", (650, 126, 36, 36)))

    def get_more(f):
        short = mark(f) == GET_MORE_SHORT
        return GetMoreInfo(
            "Iron", 5 if short else 120, 110, [],
            Target("button", "Replenish All", (200, 1000, 300, 80), f.id, ("Replenish All",)),
            nav(f, "dialog_close_x", (650, 126, 36, 36)))

    monkeypatch.setattr(screens, "parse_building_at_camera", lambda f, after_tap=False: None,
                        raising=False)
    monkeypatch.setattr(screens, "parse_building_queue", rows)
    monkeypatch.setattr(screens, "parse_upgrade_screen", upgrade)
    monkeypatch.setattr(screens, "parse_get_more", get_more)
    monkeypatch.setattr(screens, "parse_building_info", lambda f: BuildingInfo(
        "Defense Tower Lv.9", Target("button", "Upgrade", (527, 601, 168, 55), f.id, ("Upgrade",))))
    monkeypatch.setattr(screens, "find_panel_open_tab", lambda f: nav(f, "panel_open_tab", (0, 500, 32, 100)))
    monkeypatch.setattr(screens, "find_panel_close_tab", lambda f: nav(f, "panel_close_tab", (449, 500, 32, 100)))
    monkeypatch.setattr(screens, "find_town_tab", lambda f: nav(f, "panel_town_tab", (16, 244, 130, 50)))
    monkeypatch.setattr(screens, "find_dialog_close_x", lambda f: nav(f, "dialog_close_x", (650, 126, 36, 36)))


def spy_taps(ctx):
    names = []
    real = ctx.gate.tap

    def tap(target, *, reason):
        out = real(target, reason=reason)
        if out.sent:
            names.append(target.name)
        return out

    ctx.gate.tap = tap
    return names


def frames(*marks):
    return [blank(m) for m in marks]


def test_success_path_records_end_time_and_panel_timer_wins(tmp_path, monkeypatch):
    install_fake_screens(monkeypatch)
    task, ctx, dev = make(tmp_path, frames(HOME, PANEL_IDLE, UPGRADE, PANEL_BUSY, HOME))
    names = spy_taps(ctx)
    result = task.run(ctx)
    assert names == ["panel_open_tab", "queue_arrow", "Upgrade", "panel_close_tab"]
    assert result.status == "ok"
    # the panel read (59 min) replaced the Upgrade-button duration (1 h)
    assert ctx.state.queue_end["1"] == T0 + timedelta(minutes=59)
    assert ctx.state.queue_end["0"] == T0 + timedelta(hours=2)
    assert ctx.state.queue_idle == []
    assert result.next_due == T0 + timedelta(minutes=59)
    assert ctx.state.queue_idle_expiry == T0 + timedelta(minutes=50)


def test_shortfall_replenish_all_then_upgrade_once_more(tmp_path, monkeypatch):
    install_fake_screens(monkeypatch)
    task, ctx, dev = make(tmp_path, frames(HOME, PANEL_IDLE, UPGRADE, GET_MORE, 31, PANEL_BUSY, HOME))
    names = spy_taps(ctx)
    result = task.run(ctx)
    assert names == ["panel_open_tab", "queue_arrow", "Upgrade", "Replenish All", "Upgrade",
                     "panel_close_tab"]
    assert result.status == "ok"
    assert ctx.state.counter("replenish", T0.date()) == 1


def test_still_short_after_replenish_aborts_without_more_taps(tmp_path, monkeypatch):
    install_fake_screens(monkeypatch)
    task, ctx, dev = make(tmp_path, frames(HOME, PANEL_IDLE, UPGRADE, GET_MORE, GET_MORE_SHORT,
                                           32, 11, 22, 12))
    names = spy_taps(ctx)
    result = task.run(ctx)
    assert names.count("Upgrade") == 1 and names.count("Replenish All") == 1
    # after Replenish All only dialog closing and panel navigation
    after = names[names.index("Replenish All") + 1:]
    assert set(after) <= {"dialog_close_x", "panel_open_tab", "panel_close_tab"}
    assert result.status == "skipped"
    assert ctx.state.queue_idle == ["1"]
    assert result.next_due == T0 + FALLBACK  # slow fallback, not hammering
    assert ctx.state.counter("replenish", T0.date()) == 1


def test_unknown_screen_after_replenish_all_aborts_touching_nothing(tmp_path, monkeypatch):
    install_fake_screens(monkeypatch)
    task, ctx, dev = make(tmp_path, frames(HOME, PANEL_IDLE, UPGRADE, GET_MORE, UNKNOWN, 11, 22, 12))
    names = spy_taps(ctx)
    result = task.run(ctx)
    assert names[:4] == ["panel_open_tab", "queue_arrow", "Upgrade", "Replenish All"]
    assert set(names[4:]) <= {"panel_open_tab", "panel_close_tab"}
    assert dev.backs == 1  # only the recovery back from the unknown screen
    assert result.status == "skipped"


def test_daily_replenish_cap_respected(tmp_path, monkeypatch):
    install_fake_screens(monkeypatch)
    state = State()
    state.bump("replenish", T0.date(), 3)
    task, ctx, dev = make(tmp_path, frames(HOME, PANEL_IDLE, UPGRADE, GET_MORE, 11, 22, 12),
                          cfg={"tasks": {"construction": {"max_replenish_per_day": 3}}}, state=state)
    names = spy_taps(ctx)
    result = task.run(ctx)
    assert "Replenish All" not in names
    assert state.counter("replenish", T0.date()) == 3
    assert result.status == "skipped"


def test_replenish_disabled_in_config(tmp_path, monkeypatch):
    install_fake_screens(monkeypatch)
    task, ctx, dev = make(tmp_path, frames(HOME, PANEL_IDLE, UPGRADE, GET_MORE, 11, 22, 12),
                          cfg={"tasks": {"construction": {"replenish": False}}})
    names = spy_taps(ctx)
    task.run(ctx)
    assert "Replenish All" not in names


@pytest.mark.parametrize("attempts", [1, 2, 3])
def test_max_attempts_per_slot_respected(tmp_path, monkeypatch, attempts):
    install_fake_screens(monkeypatch)
    # the arrow tap never leaves the panel
    task, ctx, dev = make(tmp_path, frames(HOME, 20, 20, 20, 20, 12, 12, 12, 12, 12),
                          cfg={"tasks": {"construction": {"max_attempts_per_slot": attempts}}})
    names = spy_taps(ctx)
    result = task.run(ctx)
    assert names.count("queue_arrow") == attempts
    assert "Upgrade" not in names
    assert result.status in ("skipped", "aborted")


@pytest.mark.parametrize("bad", ["Finish", "Stop"])
def test_finish_or_stop_target_from_buggy_parser_is_refused(tmp_path, monkeypatch, bad):
    box = (300, 900, 120, 60)
    install_fake_screens(monkeypatch, upgrade_button=lambda f: Target("button", bad, box, f.id, (bad,)))
    task, ctx, dev = make(tmp_path, frames(HOME, PANEL_IDLE, UPGRADE, 11, 22, 12))
    names = spy_taps(ctx)
    result = task.run(ctx)
    assert bad not in names
    assert not any(inside(p, box) for p in dev.taps)
    assert result.status == "aborted" and "refused" in result.notes


def test_upgrade_still_showing_after_tap_aborts_slot(tmp_path, monkeypatch):
    install_fake_screens(monkeypatch)
    task, ctx, dev = make(tmp_path, frames(HOME, PANEL_IDLE, UPGRADE, 31, 31, 31, 11, 22, 12))
    names = spy_taps(ctx)
    result = task.run(ctx)
    assert names.count("Upgrade") == 1
    assert result.status == "skipped"


def test_no_upgrade_button_skips_slot(tmp_path, monkeypatch):
    install_fake_screens(monkeypatch)
    monkeypatch.setattr(screens, "parse_upgrade_screen", lambda f: UpgradeInfo("X", [], None, None, False, None))
    task, ctx, dev = make(tmp_path, frames(HOME, PANEL_IDLE, UPGRADE, 11, 22, 12))
    names = spy_taps(ctx)
    result = task.run(ctx)
    assert "Upgrade" not in names
    assert result.status == "skipped"


def test_zero_rows_is_a_failure(tmp_path, monkeypatch):
    install_fake_screens(monkeypatch)
    monkeypatch.setattr(screens, "parse_building_queue", lambda f: [])
    task, ctx, dev = make(tmp_path, frames(HOME, PANEL_IDLE, PANEL_IDLE, 11))
    result = task.run(ctx)
    assert result.status == "failed"


# ------------------------------------------------------------------ (iv) need native fixtures
def need(fixtures_dir, name):
    if not (fixtures_dir / f"{name}.png").exists():
        pytest.skip(f"fixture {name}.png missing: capture it with `python kingshot.py shot {name}` "
                    f"and copy it to tests/fixtures/{name}.png")


def test_upgrade_screen_taps_upgrade_never_finish(tmp_path, fixtures_dir):
    need(fixtures_dir, "upgrade_screen")
    task, ctx, dev = make(tmp_path, fx(fixtures_dir, "upgrade_screen", "home"))
    frame = dev.screenshot()
    info = screens.parse_upgrade_screen(frame)
    assert info.finish_seen and info.upgrade_button.name == "Upgrade"
    task._upgrade(ctx, 1, frame)
    assert len(dev.taps) == 1 and inside(dev.taps[0], info.upgrade_button.box)


def test_get_more_dialog_taps_replenish_all(tmp_path, fixtures_dir):
    need(fixtures_dir, "get_more_dialog")
    need(fixtures_dir, "upgrade_screen")
    task, ctx, dev = make(tmp_path, fx(fixtures_dir, "get_more_dialog", "upgrade_screen"))
    frame = dev.screenshot()
    info = screens.parse_get_more(frame)
    assert task._replenish(ctx, frame) is True
    assert len(dev.taps) == 1 and inside(dev.taps[0], info.replenish_all.box)


def test_prerequisite_blocked_offers_no_upgrade(tmp_path, fixtures_dir):
    need(fixtures_dir, "prerequisite_blocked")
    frame = load(fixtures_dir, "prerequisite_blocked")
    info = screens.parse_upgrade_screen(frame) if screens.identify(frame) == Screen.UPGRADE else None
    assert info is None or info.upgrade_button is None


def test_queue_both_busy_taps_nothing_but_closing(tmp_path, fixtures_dir):
    need(fixtures_dir, "queue_both_busy")
    task, ctx, dev = make(tmp_path, fx(fixtures_dir, "queue_both_busy", "home"))
    result = task.run(ctx)
    assert len(dev.taps) == 1 and inside(dev.taps[0], (449, 500, 32, 100))
    assert result.status == "ok"
    assert result.next_due == min(ctx.state.queue_end.values())
    assert len(ctx.state.queue_end) == 2


def test_queue_both_idle_goes_for_the_first_arrow(tmp_path, fixtures_dir):
    need(fixtures_dir, "queue_both_idle")
    task, ctx, dev = make(tmp_path, fx(fixtures_dir, "queue_both_idle"), live=False)
    rows = screens.parse_building_queue(load(fixtures_dir, "queue_both_idle"))
    assert [r.state for r in rows] == ["idle", "idle"] and all(r.arrow for r in rows)
    result = task.run(ctx)
    assert result.status == "dry_run_stopped" and "row 0" in result.notes
    assert dev.taps == []


# ------------------------------------------------------------------ building info sheet
INFO = 60


def test_real_fixtures_info_sheet_upgrade_tap_is_inside_detected_button(tmp_path, fixtures_dir):
    # home -> panel -> arrow -> info sheet (real captures) -> tap its Upgrade -> blank (unknown)
    task, ctx, dev = make(tmp_path, fx(fixtures_dir, "home", "home_panel_open",
                                       "building_info_sheet") + [blank()])
    names = spy_taps(ctx)
    result = task.run(ctx)
    assert names[:3] == ["panel_open_tab", "queue_arrow", "Upgrade"]
    button = screens.parse_building_info(load(fixtures_dir, "building_info_sheet")).upgrade_button
    assert inside(dev.taps[2], button.box)
    assert not inside(dev.taps[2], (500, 700, 220, 120))  # not the Equipped button
    assert names.count("Upgrade") == 1  # the unknown screen after it is not tapped
    assert result.status in ("aborted", "skipped")


def test_arrow_info_sheet_upgrade_screen_upgrade(tmp_path, monkeypatch):
    install_fake_screens(monkeypatch)
    task, ctx, dev = make(tmp_path, frames(HOME, PANEL_IDLE, INFO, UPGRADE, PANEL_BUSY, HOME))
    names = spy_taps(ctx)
    result = task.run(ctx)
    assert names == ["panel_open_tab", "queue_arrow", "Upgrade", "Upgrade", "panel_close_tab"]
    assert result.status == "ok"
    assert ctx.state.queue_end["1"] == T0 + timedelta(minutes=59)


def test_info_sheet_upgrade_leads_to_get_more_then_replenish_and_upgrade(tmp_path, monkeypatch):
    install_fake_screens(monkeypatch)
    task, ctx, dev = make(tmp_path, frames(HOME, PANEL_IDLE, INFO, GET_MORE, UPGRADE,
                                           PANEL_BUSY, HOME))
    names = spy_taps(ctx)
    result = task.run(ctx)
    assert names == ["panel_open_tab", "queue_arrow", "Upgrade", "Replenish All", "Upgrade",
                     "panel_close_tab"]
    assert result.status == "ok"
    assert ctx.state.counter("replenish", T0.date()) == 1


def test_info_sheet_get_more_still_short_after_replenish_does_not_loop(tmp_path, monkeypatch):
    install_fake_screens(monkeypatch)
    # after Replenish All the Upgrade screen shows, but tapping Upgrade returns to Get More
    task, ctx, dev = make(tmp_path, frames(HOME, PANEL_IDLE, INFO, GET_MORE, UPGRADE, GET_MORE_SHORT,
                                           11, 22, 12))
    names = spy_taps(ctx)
    result = task.run(ctx)
    assert names.count("Replenish All") == 1
    assert names.count("Upgrade") == 2  # sheet + one retry on the Upgrade screen, no more
    assert result.status == "skipped"


def test_info_sheet_upgrade_to_unknown_screen_stops_safely(tmp_path, monkeypatch):
    install_fake_screens(monkeypatch)
    task, ctx, dev = make(tmp_path, frames(HOME, PANEL_IDLE, INFO, UNKNOWN, UNKNOWN, UNKNOWN, 11,
                                           22, 12))
    names = spy_taps(ctx)
    result = task.run(ctx)
    assert names.count("Upgrade") == 1 and "Replenish All" not in names
    assert result.status == "skipped"
    assert dev.backs <= 3


def test_info_sheet_without_upgrade_button_is_not_tapped(tmp_path, monkeypatch):
    install_fake_screens(monkeypatch)
    monkeypatch.setattr(screens, "parse_building_info", lambda f: BuildingInfo("x", None))
    task, ctx, dev = make(tmp_path, frames(HOME, PANEL_IDLE, INFO, 11, 22, 12))
    names = spy_taps(ctx)
    task.run(ctx)
    assert "Upgrade" not in names
    assert dev.backs == 1  # closes the sheet with BACK


@pytest.mark.parametrize("bad", ["Finish", "Stop", "Equipped"])
def test_info_sheet_bad_target_is_refused(tmp_path, monkeypatch, bad):
    install_fake_screens(monkeypatch)
    box = (527, 601, 168, 55)
    monkeypatch.setattr(screens, "parse_building_info", lambda f: BuildingInfo(
        "x", Target("button", bad, box, f.id, (bad,))))
    task, ctx, dev = make(tmp_path, frames(HOME, PANEL_IDLE, INFO, 11, 22, 12))
    names = spy_taps(ctx)
    result = task.run(ctx)
    assert bad not in names and not any(inside(p, box) for p in dev.taps)
    assert result.status == "aborted" and "refused" in result.notes


def test_finish_never_tapped_on_upgrade_screen_after_sheet(tmp_path, fixtures_dir, monkeypatch):
    # The Upgrade screen offers Finish (with a gem price) next to Upgrade; only Upgrade may be hit.
    install_fake_screens(monkeypatch)
    finish_box = (30, 900, 300, 90)
    monkeypatch.setattr(screens, "parse_upgrade_screen", lambda f: UpgradeInfo(
        "Barracks", [], Target("button", "Upgrade", (390, 900, 300, 90), f.id, ("Upgrade",)),
        DURATION, True, None))
    task, ctx, dev = make(tmp_path, frames(HOME, PANEL_IDLE, INFO, UPGRADE, PANEL_BUSY, HOME))
    names = spy_taps(ctx)
    task.run(ctx)
    assert names.count("Upgrade") == 2
    assert not any(inside(p, finish_box) for p in dev.taps)


# ------------------------------------------------------------ floating hex menu (Infirmary)
MENU = 61
HEX_BOX = (325, 724, 72, 72)


def install_menu(monkeypatch, hexagon=True):
    install_fake_screens(monkeypatch)
    SCREEN_BY_MARK[MENU] = Screen.BUILDING_MENU
    monkeypatch.setattr(screens, "parse_upgrade_hex", lambda f: nav(f, "menu_upgrade_hex", HEX_BOX)
                        if hexagon else None, raising=False)


def test_menu_hex_then_info_sheet_then_header_upgrade_then_requirements(tmp_path, monkeypatch):
    install_menu(monkeypatch)
    task, ctx, dev = make(tmp_path, frames(HOME, PANEL_IDLE, MENU, 60, UPGRADE, PANEL_BUSY, HOME))
    names = spy_taps(ctx)
    result = task.run(ctx)
    assert names == ["panel_open_tab", "queue_arrow", "menu_upgrade_hex", "Upgrade", "Upgrade",
                     "panel_close_tab"]
    assert inside(dev.taps[2], HEX_BOX) and result.status == "ok"


def test_menu_hex_straight_to_requirements(tmp_path, monkeypatch):
    install_menu(monkeypatch)
    task, ctx, dev = make(tmp_path, frames(HOME, PANEL_IDLE, MENU, UPGRADE, PANEL_BUSY, HOME))
    names = spy_taps(ctx)
    result = task.run(ctx)
    assert names == ["panel_open_tab", "queue_arrow", "menu_upgrade_hex", "Upgrade", "panel_close_tab"]
    assert result.status == "ok"


def test_menu_hex_then_shortfall_replenish(tmp_path, monkeypatch):
    install_menu(monkeypatch)
    task, ctx, dev = make(tmp_path, frames(HOME, PANEL_IDLE, MENU, GET_MORE, 31, PANEL_BUSY, HOME))
    names = spy_taps(ctx)
    task.run(ctx)
    assert names[:5] == ["panel_open_tab", "queue_arrow", "menu_upgrade_hex", "Replenish All", "Upgrade"]


def test_unknown_after_menu_hex_backs_out_with_back_not_taps(tmp_path, monkeypatch):
    install_menu(monkeypatch)
    task, ctx, dev = make(tmp_path, frames(HOME, PANEL_IDLE, MENU, UNKNOWN, 11, 22, 12))
    names = spy_taps(ctx)
    result = task.run(ctx)
    assert names.count("menu_upgrade_hex") == 1 and "Upgrade" not in names
    assert set(names[3:]) <= {"panel_open_tab", "panel_close_tab"}
    assert 1 <= dev.backs <= 3 and result.status == "skipped"


def test_menu_still_shown_after_hex_tap_is_not_tapped_again(tmp_path, monkeypatch):
    install_menu(monkeypatch)
    task, ctx, dev = make(tmp_path, frames(HOME, PANEL_IDLE, MENU, MENU, MENU, MENU, 11, 22, 12))
    names = spy_taps(ctx)
    task.run(ctx)
    assert names.count("menu_upgrade_hex") == 1 and dev.backs <= 3


def test_menu_without_usable_hex_taps_nothing_and_uses_back(tmp_path, monkeypatch):
    install_menu(monkeypatch, hexagon=False)
    task, ctx, dev = make(tmp_path, frames(HOME, PANEL_IDLE, MENU, MENU, MENU, 11, 22, 12))
    names = spy_taps(ctx)
    task.run(ctx)
    assert "menu_upgrade_hex" not in names and "Upgrade" not in names
    assert 1 <= dev.backs <= 3


# ------------------------------------------------------------ tutorial hand dismissal
HAND_UPGRADE, HAND_INFO, HAND_UPGRADE_STAYS = 70, 71, 72
DISMISS_BOX = (343, 525, 80, 24)


def install_hand(monkeypatch, spot=True):
    install_fake_screens(monkeypatch)
    SCREEN_BY_MARK.update({70: Screen.UPGRADE, 71: Screen.BUILDING_INFO, 72: Screen.UPGRADE})
    monkeypatch.setattr(screens, "parse_dismiss_hand", lambda f: nav(f, "dismiss_hand", DISMISS_BOX)
                        if spot and mark(f) in (70, 71, 72) else None, raising=False)


def test_hand_on_info_sheet_is_dismissed_once_then_normal_label_path(tmp_path, monkeypatch):
    install_hand(monkeypatch)
    task, ctx, dev = make(tmp_path, frames(HOME, PANEL_IDLE, HAND_INFO, 60, UPGRADE, PANEL_BUSY, HOME))
    names = spy_taps(ctx)
    result = task.run(ctx)
    assert names == ["panel_open_tab", "queue_arrow", "dismiss_hand", "Upgrade", "Upgrade",
                     "panel_close_tab"]
    assert inside(dev.taps[2], DISMISS_BOX) and result.status == "ok"


def test_hand_on_requirements_screen_is_dismissed_once(tmp_path, monkeypatch):
    install_hand(monkeypatch)
    task, ctx, dev = make(tmp_path, frames(HOME, PANEL_IDLE, HAND_UPGRADE, UPGRADE, PANEL_BUSY, HOME))
    names = spy_taps(ctx)
    result = task.run(ctx)
    assert names == ["panel_open_tab", "queue_arrow", "dismiss_hand", "Upgrade", "panel_close_tab"]
    assert result.status == "ok"


def test_hand_persisting_after_dismissal_uses_the_colour_fallback_without_a_second_tap(tmp_path, monkeypatch):
    install_hand(monkeypatch)
    task, ctx, dev = make(tmp_path, frames(HOME, PANEL_IDLE, HAND_UPGRADE, HAND_UPGRADE_STAYS,
                                           PANEL_BUSY, HOME))
    names = spy_taps(ctx)
    result = task.run(ctx)
    assert names.count("dismiss_hand") == 1 and names.count("Upgrade") == 1
    assert result.status == "ok"


def test_window_closed_by_the_dismissal_backs_out_and_aborts_the_slot(tmp_path, monkeypatch):
    install_hand(monkeypatch)
    task, ctx, dev = make(tmp_path, frames(HOME, PANEL_IDLE, HAND_UPGRADE, 11, 22, 12))
    names = spy_taps(ctx)
    result = task.run(ctx)
    assert names.count("dismiss_hand") == 1 and "Upgrade" not in names
    assert result.status in ("skipped", "aborted") and dev.backs <= 3


def test_unknown_screen_after_dismissal_backs_out_with_back_only(tmp_path, monkeypatch):
    install_hand(monkeypatch)
    task, ctx, dev = make(tmp_path, frames(HOME, PANEL_IDLE, HAND_INFO, UNKNOWN, 11, 22, 12))
    names = spy_taps(ctx)
    task.run(ctx)
    assert names.count("dismiss_hand") == 1 and "Upgrade" not in names
    assert set(names[3:]) <= {"panel_open_tab", "panel_close_tab"} and 1 <= dev.backs <= 3


def test_no_verified_blank_spot_means_no_dismissal_tap(tmp_path, monkeypatch):
    install_hand(monkeypatch, spot=False)
    task, ctx, dev = make(tmp_path, frames(HOME, PANEL_IDLE, HAND_UPGRADE, PANEL_BUSY, HOME))
    names = spy_taps(ctx)
    task.run(ctx)
    assert "dismiss_hand" not in names and names.count("Upgrade") == 1


# ------------------------------------------------------------ building at the camera (bubble)
BUILDING_BOX = (280, 510, 120, 110)


def install_bubble(monkeypatch):
    install_menu(monkeypatch)
    monkeypatch.setattr(screens, "parse_building_at_camera", lambda f, after_tap=False: nav(
        f, "building_at_camera", BUILDING_BOX) if after_tap and mark(f) in (11, 12) else None,
        raising=False)


def test_city_view_after_arrow_taps_the_building_once_then_menu_flow(tmp_path, monkeypatch):
    install_bubble(monkeypatch)
    task, ctx, dev = make(tmp_path, frames(HOME, PANEL_IDLE, 11, MENU, 60, UPGRADE, PANEL_BUSY, HOME))
    names = spy_taps(ctx)
    result = task.run(ctx)
    assert names == ["panel_open_tab", "queue_arrow", "building_at_camera", "menu_upgrade_hex",
                     "Upgrade", "Upgrade", "panel_close_tab"]
    assert inside(dev.taps[2], BUILDING_BOX) and result.status == "ok"


def test_city_view_after_arrow_then_info_sheet(tmp_path, monkeypatch):
    install_bubble(monkeypatch)
    task, ctx, dev = make(tmp_path, frames(HOME, PANEL_IDLE, 11, 60, UPGRADE, PANEL_BUSY, HOME))
    names = spy_taps(ctx)
    task.run(ctx)
    assert names[:5] == ["panel_open_tab", "queue_arrow", "building_at_camera", "Upgrade", "Upgrade"]


def test_still_city_after_building_tap_retries_the_arrow_once_without_a_second_building_tap(
        tmp_path, monkeypatch):
    install_bubble(monkeypatch)
    task, ctx, dev = make(tmp_path, frames(HOME, PANEL_IDLE, 11, 12, PANEL_IDLE, UPGRADE,
                                           PANEL_BUSY, HOME))
    names = spy_taps(ctx)
    result = task.run(ctx)
    assert names == ["panel_open_tab", "queue_arrow", "building_at_camera", "panel_open_tab",
                     "queue_arrow", "Upgrade", "panel_close_tab"]
    assert result.status == "ok"


def test_city_view_twice_never_taps_the_building_a_second_time(tmp_path, monkeypatch):
    install_bubble(monkeypatch)
    task, ctx, dev = make(tmp_path, frames(HOME, PANEL_IDLE, 11, 12, PANEL_IDLE, 11, 12, 11, 22, 12))
    names = spy_taps(ctx)
    task.run(ctx)
    assert names.count("building_at_camera") == 1 and names.count("queue_arrow") <= 2
    assert "Upgrade" not in names and dev.backs <= 3


def test_unknown_after_building_tap_backs_out_with_back_only(tmp_path, monkeypatch):
    install_bubble(monkeypatch)
    task, ctx, dev = make(tmp_path, frames(HOME, PANEL_IDLE, 11, UNKNOWN, 11, 22, 12))
    names = spy_taps(ctx)
    task.run(ctx)
    assert names.count("building_at_camera") == 1 and "Upgrade" not in names
    assert 1 <= dev.backs <= 3


def test_aborted_run_still_remembers_the_idle_queue_for_the_fallback_retry(tmp_path, fixtures_dir):
    # Regression (live, 08:07): the gem guard refused a tap mid-flow, the run aborted, and the idle
    # queue was never recorded, so construction waited for the OTHER queue's end time (an hour).
    task, ctx, dev = make(tmp_path, fx(fixtures_dir, "home", "home_panel_open") + [blank()])
    result = task.run(ctx)
    assert result.status == "aborted"
    assert ctx.state.queue_idle == ["1"]
    ctx.state.task("construction").last_run = T0
    # busy queue 0 ends in 2 h, but the idle queue 1 brings the retry in at the fallback (30 min)
    assert task.next_due(ctx.state, T0) == T0 + FALLBACK
