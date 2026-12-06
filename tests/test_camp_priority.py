"""Construction outranks troops: a camp construction wants is held back from training."""
import logging
import random
from datetime import timedelta

import pytest

from ksbot import screens
from ksbot.config import config_from_dict
from ksbot.state import State
from ksbot.tasks.construction import ConstructionTask
from test_troop_training import (HOME, T0, BuildingMenu, install, make)

PANEL_IDLE_INFANTRY, PANEL_COMPLETED_TICK = 20, 28


def held(*types, at=T0):
    s = State()
    for t in types:
        s.camp_wanted[t] = at
    return s


def test_state_round_trips_and_expires():
    s = held("infantry")
    again = State.from_dict(s.to_dict())
    assert again.camp_wanted == s.camp_wanted
    assert again.camps_held(T0 + timedelta(hours=1)) == {"infantry"}
    assert again.camps_held(T0 + timedelta(hours=13)) == set()  # a missed clear cannot stick


def test_state_without_the_field_loads():
    d = State().to_dict()
    del d["camp_wanted"]
    assert State.from_dict(d).camp_wanted == {}


def test_held_idle_camp_is_not_trained(tmp_path, monkeypatch):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, [HOME, PANEL_IDLE_INFANTRY, HOME],
                                 state=held("infantry"))
    result = task.run(ctx)
    assert "Train" not in names and "queue_arrow" not in names
    assert ctx.state.training_idle == []  # held, so no idle-retry loop either
    assert result.status == "ok"


def test_unheld_idle_camp_is_still_trained(tmp_path, monkeypatch):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, [HOME, PANEL_IDLE_INFANTRY, 70, 71, 73, HOME],
                                 state=held("cavalry"))
    task.run(ctx)
    assert "Train" in names


def test_held_completed_camp_is_collected_but_not_trained(tmp_path, monkeypatch):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, [HOME, PANEL_COMPLETED_TICK, HOME, HOME, HOME],
                                 state=held("infantry"))
    task.run(ctx)
    assert "queue_check" in names
    assert "Train" not in names


def test_construction_wakes_when_the_held_camp_finishes():
    task = ConstructionTask(config_from_dict({}))
    s = held("infantry")
    s.task("construction").last_run = T0
    assert task.next_due(s, T0) is None
    s.training_end["infantry"] = T0 + timedelta(minutes=40)
    assert task.next_due(s, T0) == T0 + timedelta(minutes=40)
    s.training_end["infantry"] = T0 - timedelta(minutes=5)  # stale: must not cause a wake storm
    assert task.next_due(s, T0) is None
    s.training_end["infantry"] = T0 + timedelta(minutes=40)
    assert task.next_due(s, T0 + timedelta(hours=13)) is None  # entry expired


@pytest.mark.parametrize("title,troop", [("Barracks", "infantry"), ("Stable", "cavalry"),
                                         ("Archery Range", "archer"), ("Range", "archer")])
def test_construction_notes_the_camp(tmp_path, monkeypatch, title, troop):
    install(monkeypatch)
    monkeypatch.setattr(screens, "parse_building_menu", lambda f: BuildingMenu(title, None))
    _, ctx, _, _ = make(tmp_path, [HOME])
    ctx.state.training_end[troop] = T0 + timedelta(minutes=30)
    ConstructionTask(config_from_dict({}))._note_camp_wanted(ctx, 1, ctx.device.screenshot())
    assert ctx.state.camp_wanted == {troop: T0}


def test_camp_not_known_to_be_training_is_not_held(tmp_path, monkeypatch):
    install(monkeypatch)
    monkeypatch.setattr(screens, "parse_building_menu", lambda f: BuildingMenu("Barracks", None))
    _, ctx, _, _ = make(tmp_path, [HOME])
    task = ConstructionTask(config_from_dict({}))
    task._note_camp_wanted(ctx, 1, ctx.device.screenshot())  # no end time known
    ctx.state.training_end["infantry"] = T0 - timedelta(minutes=1)  # already past
    task._note_camp_wanted(ctx, 1, ctx.device.screenshot())
    assert ctx.state.camp_wanted == {}


def test_renoting_keeps_the_first_seen_time(tmp_path, monkeypatch):
    install(monkeypatch)
    monkeypatch.setattr(screens, "parse_building_menu", lambda f: BuildingMenu("Barracks", None))
    _, ctx, _, _ = make(tmp_path, [HOME])
    task = ConstructionTask(config_from_dict({}))
    first = T0 - timedelta(hours=5)
    task._prev_wanted = {"infantry": first}
    ctx.state.training_end["infantry"] = T0 + timedelta(minutes=30)
    task._note_camp_wanted(ctx, 1, ctx.device.screenshot())
    assert ctx.state.camp_wanted == {"infantry": first}


def test_construction_ignores_a_menu_that_is_not_a_camp(tmp_path, monkeypatch):
    install(monkeypatch)
    monkeypatch.setattr(screens, "parse_building_menu", lambda f: BuildingMenu("", None))
    _, ctx, _, _ = make(tmp_path, [HOME])
    ConstructionTask(config_from_dict({}))._note_camp_wanted(ctx, 1, ctx.device.screenshot())
    assert ctx.state.camp_wanted == {}
