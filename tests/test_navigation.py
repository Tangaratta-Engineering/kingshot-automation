import logging
import random
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from ksbot import navigation, screens
from ksbot.config import config_from_dict
from ksbot.device import FakeDevice, TapGate
from ksbot.navigation import DryRunStop, NavigationError
from ksbot.safety import Budget
from ksbot.screens import Screen
from ksbot.state import State
from ksbot.tasks.base import Context

T0 = datetime(2026, 12, 3, 12, 0, 0, tzinfo=timezone(timedelta(hours=10)))


def blank():
    return np.zeros((1280, 720, 3), np.uint8)


def make_ctx(tmp_path, frames, *, live=True, advance=True, gem=lambda img, box: False):
    dev = FakeDevice(frames, advance_on_tap=advance)
    gate = TapGate(dev, live=live, stop_file=tmp_path / "STOP", budget=Budget(100, 1000),
                   gem_check=gem, shots_dir=tmp_path / "shots", rng=random.Random(1))
    sleeps: list[float] = []
    ctx = Context(device=dev, gate=gate, config=config_from_dict({}, root=tmp_path), state=State(),
                  log=logging.getLogger("test"), live=live, now=lambda: T0, sleep=sleeps.append,
                  rng=random.Random(2))
    ctx.sleeps = sleeps  # type: ignore[attr-defined]
    return ctx, dev


def inside(point, box):
    x, y, w, h = box
    return x <= point[0] <= x + w and y <= point[1] <= y + h


def find(fixtures_dir, name, finder):
    import cv2
    from ksbot.model import Frame

    frame = Frame(cv2.imread(str(fixtures_dir / f"{name}.png")), 0, T0)
    target = finder(frame)
    assert target is not None, (name, finder)
    return target.box


def fx(fixtures_dir, *names):
    return [fixtures_dir / f"{n}.png" for n in names]


def test_ensure_home_closes_panel_with_one_tap(tmp_path, fixtures_dir):
    ctx, dev = make_ctx(tmp_path, fx(fixtures_dir, "home_panel_open", "home"))
    frame = navigation.ensure_home(ctx)
    assert len(dev.taps) == 1 and dev.backs == 0
    assert inside(dev.taps[0], find(fixtures_dir, "home_panel_open", screens.find_panel_close_tab))
    assert screens.identify(frame) == Screen.HOME


def test_ensure_home_from_home_does_nothing(tmp_path, fixtures_dir):
    ctx, dev = make_ctx(tmp_path, fx(fixtures_dir, "home"))
    navigation.ensure_home(ctx)
    assert dev.taps == [] and dev.backs == 0


def test_ensure_home_from_war_uses_back_arrow(tmp_path, fixtures_dir):
    ctx, dev = make_ctx(tmp_path, fx(fixtures_dir, "war_rally", "alliance", "home"))
    navigation.ensure_home(ctx)
    assert len(dev.taps) == 2
    assert inside(dev.taps[0], find(fixtures_dir, "war_rally", screens.find_back_arrow))
    assert inside(dev.taps[1], find(fixtures_dir, "alliance", screens.find_back_arrow))


def test_ensure_home_closes_auto_join_dialog_never_restart_or_stop(tmp_path, fixtures_dir):
    ctx, dev = make_ctx(tmp_path, fx(fixtures_dir, "auto_join_running", "home"))
    navigation.ensure_home(ctx)
    assert len(dev.taps) == 1
    assert inside(dev.taps[0], find(fixtures_dir, "auto_join_running", screens.find_dialog_close_x))
    import cv2
    from ksbot.model import Frame
    parsed = screens.parse_auto_join(Frame(cv2.imread(str(fixtures_dir / "auto_join_running.png")), 0, T0))
    assert not inside(dev.taps[0], parsed.rearm_button.box)


def test_ensure_home_unknown_backs_at_most_three_then_gives_up(tmp_path):
    ctx, dev = make_ctx(tmp_path, [blank()])
    with pytest.raises(NavigationError, match="unknown screen, stopping"):
        navigation.ensure_home(ctx)
    assert dev.backs == 3 and dev.taps == []


def test_ensure_home_disconnected_gives_up(tmp_path, monkeypatch):
    ctx, dev = make_ctx(tmp_path, [blank()])
    monkeypatch.setattr(screens, "identify", lambda f: Screen.DISCONNECTED)
    with pytest.raises(navigation.GaveUp):
        navigation.ensure_home(ctx)
    assert dev.taps == [] and dev.backs == 0


def test_dry_run_stops_after_exactly_one_simulated_tap(tmp_path, fixtures_dir):
    ctx, dev = make_ctx(tmp_path, fx(fixtures_dir, "home_panel_open", "home"), live=False)
    calls = []
    real = ctx.gate.tap
    ctx.gate.tap = lambda *a, **k: (calls.append(1), real(*a, **k))[1]
    with pytest.raises(DryRunStop, match="would tap panel_close_tab"):
        navigation.ensure_home(ctx)
    assert len(calls) == 1
    assert dev.taps == [] and dev.backs == 0


def test_dry_run_back_also_stops(tmp_path):
    ctx, dev = make_ctx(tmp_path, [blank()], live=False)
    with pytest.raises(DryRunStop):
        navigation.ensure_home(ctx)
    assert dev.backs == 0


def test_refused_tap_raises_navigation_error(tmp_path, fixtures_dir):
    ctx, dev = make_ctx(tmp_path, fx(fixtures_dir, "home_panel_open", "home"),
                        gem=lambda img, box: True)
    with pytest.raises(NavigationError, match="refused"):
        navigation.ensure_home(ctx)
    assert dev.taps == []


def test_tap_pauses_like_a_human(tmp_path, fixtures_dir):
    ctx, dev = make_ctx(tmp_path, fx(fixtures_dir, "home_panel_open", "home"))
    navigation.ensure_home(ctx)
    assert any(0.8 <= s <= 2.0 for s in ctx.sleeps)


def test_goto_auto_join_taps_in_order_inside_detected_boxes(tmp_path, fixtures_dir):
    ctx, dev = make_ctx(tmp_path, fx(fixtures_dir, "home", "alliance", "war_rally", "auto_join_locked"))
    frame = navigation.goto_auto_join(ctx)
    assert screens.identify(frame) == Screen.AUTO_JOIN
    assert len(dev.taps) == 3
    boxes = [find(fixtures_dir, "home", screens.find_nav_alliance),
             find(fixtures_dir, "alliance", screens.find_war_tile),
             find(fixtures_dir, "war_rally", screens.find_auto_join_button)]
    for point, box in zip(dev.taps, boxes):
        assert inside(point, box)


def test_goto_auto_join_already_there_taps_nothing(tmp_path, fixtures_dir):
    ctx, dev = make_ctx(tmp_path, fx(fixtures_dir, "auto_join_running"))
    navigation.goto_auto_join(ctx)
    assert dev.taps == []


def test_goto_auto_join_continues_from_war(tmp_path, fixtures_dir):
    ctx, dev = make_ctx(tmp_path, fx(fixtures_dir, "war_rally", "auto_join_locked"))
    navigation.goto_auto_join(ctx)
    assert len(dev.taps) == 1


def test_wait_for_needs_two_consecutive_frames(tmp_path, fixtures_dir):
    ctx, dev = make_ctx(tmp_path, fx(fixtures_dir, "home", "home_panel_open", "home_panel_open"),
                        advance=False)
    frame, screen = navigation.wait_for(ctx, {Screen.HOME_PANEL_OPEN})
    assert screen == Screen.HOME_PANEL_OPEN
    assert frame.id == 3  # home (ignored), then two panel frames
    assert ctx.sleeps  # slept between polls through the injectable sleep


def test_wait_for_times_out_naming_last_screen(tmp_path, fixtures_dir):
    ctx, dev = make_ctx(tmp_path, fx(fixtures_dir, "home"))
    with pytest.raises(NavigationError, match="HOME"):
        navigation.wait_for(ctx, {Screen.WAR}, timeout_s=3)


def test_open_building_panel_from_home(tmp_path, fixtures_dir):
    ctx, dev = make_ctx(tmp_path, fx(fixtures_dir, "home", "home_panel_open"))
    frame = navigation.open_building_panel(ctx)
    assert len(dev.taps) == 1
    assert inside(dev.taps[0], find(fixtures_dir, "home", screens.find_panel_open_tab))
    assert screens.identify(frame) == Screen.HOME_PANEL_OPEN


def test_open_building_panel_already_open_taps_nothing(tmp_path, fixtures_dir):
    ctx, dev = make_ctx(tmp_path, fx(fixtures_dir, "home_panel_open"))
    navigation.open_building_panel(ctx)
    assert dev.taps == []


def test_open_building_panel_switches_to_town_tab_when_queue_hidden(tmp_path, fixtures_dir, monkeypatch):
    ctx, dev = make_ctx(tmp_path, fx(fixtures_dir, "home_panel_open", "home_panel_open"))
    real = screens.parse_building_queue
    seen = []

    def parse(frame):
        seen.append(frame.id)
        return [] if len(seen) == 1 else real(frame)

    monkeypatch.setattr(screens, "parse_building_queue", parse)
    navigation.open_building_panel(ctx)
    assert len(dev.taps) == 1
    assert inside(dev.taps[0], find(fixtures_dir, "home_panel_open", screens.find_town_tab))


def test_ensure_home_closes_building_info_sheet_with_back_only(tmp_path, fixtures_dir):
    ctx, dev = make_ctx(tmp_path, fx(fixtures_dir, "building_info_sheet", "home"))
    navigation.ensure_home(ctx)
    assert dev.backs == 1 and dev.taps == []  # never taps the sheet's Upgrade


def test_goto_war_stops_at_war_without_tapping_auto_join(tmp_path, fixtures_dir):
    ctx, dev = make_ctx(tmp_path, fx(fixtures_dir, "home", "alliance", "war_rally_auto_joining"))
    frame, screen = navigation.goto_war(ctx)
    assert screen == Screen.WAR and len(dev.taps) == 2
    assert not any(inside(p, screens.find_auto_join_button(frame).box) for p in dev.taps)


# ------------------------------------------------ troop training / world map screens

def _derived(name):
    import cv2
    from pathlib import Path
    return cv2.imread(str(Path(__file__).parent / "fixtures" / "derived" / f"{name}.png"))


def _gem():
    from ksbot.vision import gem_icon_in_region
    return gem_icon_in_region


def test_ensure_home_building_menu_uses_bounded_back(tmp_path, fixtures_dir):
    ctx, dev = make_ctx(tmp_path, [_derived("building_menu_train"), fx(fixtures_dir, "home")[0]])
    frame = navigation.ensure_home(ctx)
    assert dev.backs == 1 and dev.taps == []
    assert screens.identify(frame) == Screen.HOME


def test_ensure_home_building_menu_stuck_gives_up_after_three_backs(tmp_path):
    ctx, dev = make_ctx(tmp_path, [_derived("building_menu_train")], advance=False)
    with pytest.raises(navigation.GaveUp):
        navigation.ensure_home(ctx)
    assert dev.backs == navigation.MAX_UNKNOWN_BACKS and dev.taps == []


@pytest.mark.parametrize("name", ["training_screen_hand", "training_in_progress"])
def test_ensure_home_training_taps_back_arrow(tmp_path, fixtures_dir, name):
    ctx, dev = make_ctx(tmp_path, [_derived(name), fx(fixtures_dir, "home")[0]])
    img = _derived(name)
    from ksbot.model import Frame
    box = screens.find_back_arrow(Frame(img, 0, T0)).box
    navigation.ensure_home(ctx)
    assert dev.backs == 0 and len(dev.taps) == 1 and inside(dev.taps[0], box)


@pytest.mark.parametrize("name", ["training_screen_hand", "training_in_progress"])
def test_ensure_home_training_gem_guard_refusal_falls_back_to_back(tmp_path, fixtures_dir, name):
    # With the real gem guard the blue background around the arrow may refuse the tap; the
    # guard stays untouched and ensure_home uses the bounded Android BACK instead.
    ctx, dev = make_ctx(tmp_path, [_derived(name), fx(fixtures_dir, "home")[0]], gem=_gem())
    navigation.ensure_home(ctx)
    assert len(dev.taps) + dev.backs == 1


@pytest.mark.parametrize("name", ["training_screen_hand", "training_in_progress"])
def test_ensure_home_training_without_back_arrow_uses_bounded_back(tmp_path, fixtures_dir, name):
    img = _derived(name)
    img[0:110, 0:140] = (90, 80, 60)  # paint over the back arrow (template region)
    ctx, dev = make_ctx(tmp_path, [img, fx(fixtures_dir, "home")[0]])
    from ksbot.model import Frame
    assert screens.find_back_arrow(Frame(img, 0, T0)) is None
    navigation.ensure_home(ctx)
    assert dev.backs == 1 and dev.taps == []


def test_ensure_home_world_map_taps_town_then_home(tmp_path, fixtures_dir):
    ctx, dev = make_ctx(tmp_path, fx(fixtures_dir, "world_map", "home"), gem=_gem())
    box = find(fixtures_dir, "world_map", screens.find_world_town_button)
    frame = navigation.ensure_home(ctx)
    assert dev.backs == 0 and len(dev.taps) == 1 and inside(dev.taps[0], box)
    assert dev.taps[0][0] > 560 and dev.taps[0][1] > 1200  # bottom right
    assert screens.identify(frame) == Screen.HOME


def test_ensure_home_world_map_without_button_raises_not_back(tmp_path, fixtures_dir, monkeypatch):
    monkeypatch.setattr(screens, "find_world_town_button", lambda f: None)
    ctx, dev = make_ctx(tmp_path, fx(fixtures_dir, "world_map"))
    with pytest.raises(NavigationError):
        navigation.ensure_home(ctx)
    assert dev.backs == 0 and dev.taps == []


def test_open_building_panel_from_world_map_taps_town_first(tmp_path, fixtures_dir):
    ctx, dev = make_ctx(tmp_path, fx(fixtures_dir, "world_map", "home", "home_panel_open"),
                        gem=_gem())
    town = find(fixtures_dir, "world_map", screens.find_world_town_button)
    navigation.open_building_panel(ctx)
    assert len(dev.taps) == 2 and inside(dev.taps[0], town)
    assert inside(dev.taps[1], find(fixtures_dir, "home", screens.find_panel_open_tab))


def test_open_building_panel_retries_once_after_timeout(tmp_path, fixtures_dir):
    # HOME, tap (nothing opens), HOME ... timeout -> ensure_home -> retry tap -> panel opens.
    ctx, dev = make_ctx(tmp_path, fx(fixtures_dir, "home", "home", "home_panel_open"))
    frame = navigation.open_building_panel(ctx)
    assert len(dev.taps) == 2
    assert screens.identify(frame) == Screen.HOME_PANEL_OPEN


def test_open_building_panel_reraises_after_second_timeout(tmp_path, fixtures_dir):
    ctx, dev = make_ctx(tmp_path, fx(fixtures_dir, "home", "home", "home"))
    with pytest.raises(NavigationError) as exc:
        navigation.open_building_panel(ctx)
    assert not isinstance(exc.value, navigation.GaveUp)
    assert len(dev.taps) == 2


def test_open_building_panel_dry_run_stop_propagates(tmp_path, fixtures_dir):
    ctx, dev = make_ctx(tmp_path, fx(fixtures_dir, "home"), live=False)
    with pytest.raises(DryRunStop):
        navigation.open_building_panel(ctx)
