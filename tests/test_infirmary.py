"""Infirmary heal flow: parsers on the real captures, then the flow through the real TapGate."""
from datetime import datetime, timedelta
from pathlib import Path

import cv2
import pytest

from ksbot import screens
from ksbot.model import Frame
from ksbot.navigation import NavigationError
from ksbot.safety import deny_reason
from ksbot.screens import HealInfo, Requirement, Screen
from ksbot.tasks import infirmary
from test_troop_training import HOME, btn, make, nav, SCREEN_NAME

FIX = Path(__file__).parent / "fixtures" / "infirmary"


def load(name):
    return Frame(cv2.imread(str(FIX / name)), 1, datetime.now())


# ---------------------------------------------------------------- real captures
def test_screens_identified():
    assert screens.identify(load("building_menu_heal.png")) == Screen.BUILDING_MENU
    assert screens.identify(load("heal_screen.png")) == Screen.HEAL


def test_heal_hex_is_the_third_hex_only():
    f = load("building_menu_heal.png")
    hexagon = screens.parse_heal_hex(f)
    assert hexagon is not None and hexagon.name == "menu_heal_hex"
    x, y, w, h = hexagon.box
    assert x > 400 and 820 < y < 900  # right of Upgrade, above its label
    assert screens.parse_research_hex(f) is None  # a different third hex
    assert screens.parse_upgrade_hex(f).box[0] < x
    assert deny_reason(hexagon) is None


def test_heal_screen_reading():
    info = screens.parse_heal_screen(load("heal_screen.png"))
    assert info.injured == 2 and not info.shortfall
    assert [(c.have, c.need) for c in info.costs][0] == (17300000, 21)
    assert len(info.costs) == 4
    assert info.duration == timedelta(seconds=2)
    b = info.heal_button
    assert b.kind == "button" and b.name == "Heal" and deny_reason(b) is None
    assert b.box[0] > 430  # the right-hand teal button, not Quick Select or Finish
    assert screens.parse_heal_screen(load("building_menu_heal.png")) is None


# ---------------------------------------------------------------- the flow
MENU, HEAL, HEAL_DONE = 70, 90, 91
BOX_HEX, BOX_HEAL = (455, 853, 72, 72), (445, 1168, 253, 79)


def setup(monkeypatch, *, injured=2, shortfall=False, costs=True, button=True):
    SCREEN_NAME.update({MENU: "BUILDING_MENU", HEAL: "HEAL", HEAL_DONE: "HOME"})
    monkeypatch.setattr(screens, "identify", lambda f: getattr(Screen, SCREEN_NAME[int(f.image[0, 0, 0])]))
    monkeypatch.setattr(screens, "parse_heal_hex", lambda f: nav(f, "menu_heal_hex", BOX_HEX))
    monkeypatch.setattr(screens, "parse_heal_screen", lambda f: HealInfo(
        injured, [Requirement("", 100, 5, True)] if costs else [], shortfall, timedelta(seconds=2),
        btn(f, "Heal", BOX_HEAL) if button else None, None))


def run(tmp_path, monkeypatch, **kw):
    setup(monkeypatch, **kw)
    _, ctx, dev, names = make(tmp_path, [MENU, HEAL, HEAL_DONE, HOME])
    frame = dev.screenshot()
    return ctx, names, frame


def test_heals_through_hex_then_heal_button(tmp_path, monkeypatch):
    ctx, names, frame = run(tmp_path, monkeypatch)
    assert infirmary.heal_from_menu(ctx, frame) == 2
    assert names == ["menu_heal_hex", "Heal"]


def test_nothing_injured_taps_no_heal_button(tmp_path, monkeypatch):
    ctx, names, frame = run(tmp_path, monkeypatch, injured=0)
    with pytest.raises(infirmary.NothingToHeal):
        infirmary.heal_from_menu(ctx, frame)
    assert names == ["menu_heal_hex"]


@pytest.mark.parametrize("kw", [dict(shortfall=True), dict(costs=False), dict(button=False)])
def test_unsafe_heal_screens_never_tap_heal(tmp_path, monkeypatch, kw):
    ctx, names, frame = run(tmp_path, monkeypatch, **kw)
    with pytest.raises(NavigationError):
        infirmary.heal_from_menu(ctx, frame)
    assert "Heal" not in names


def test_gate_allows_heal_and_refuses_finish_and_quick_select(tmp_path, monkeypatch):
    setup(monkeypatch)
    _, ctx, dev, names = make(tmp_path, [HEAL])
    frame = dev.screenshot()
    assert ctx.gate._check(btn(frame, "Heal", BOX_HEAL)) is None
    for name in ("Finish", "Quick Select", "Speedups"):
        assert ctx.gate._check(btn(frame, name, BOX_HEAL)) is not None
