import dataclasses
import logging
import random
from datetime import datetime, timedelta, timezone

import cv2
import pytest

from ksbot import screens
from ksbot.config import config_from_dict
from ksbot.device import FakeDevice, TapGate
from ksbot.model import Frame
from ksbot.safety import Budget
from ksbot.state import State
from ksbot.tasks.auto_join import AutoJoinTask
from ksbot.tasks.base import Context

T0 = datetime(2026, 12, 3, 12, 0, 0, tzinfo=timezone(timedelta(hours=10)))
RUNNING = timedelta(hours=7, minutes=59, seconds=48)


def make(tmp_path, frames, *, live=True, aj=None):
    cfg = config_from_dict({"tasks": {"auto_join": aj or {}}}, root=tmp_path)
    dev = FakeDevice(frames, advance_on_tap=True)
    gate = TapGate(dev, live=live, stop_file=tmp_path / "STOP", budget=Budget(100, 1000),
                   gem_check=lambda img, box: False, shots_dir=tmp_path / "shots",
                   rng=random.Random(1))
    ctx = Context(device=dev, gate=gate, config=cfg, state=State(), log=logging.getLogger("test"),
                  live=live, now=lambda: T0, sleep=lambda s: None, rng=random.Random(2))
    return AutoJoinTask(cfg), ctx, dev


def fx(fixtures_dir, *names):
    return [fixtures_dir / f"{n}.png" for n in names]


def parsed(fixtures_dir, name):
    return screens.parse_auto_join(Frame(cv2.imread(str(fixtures_dir / f"{name}.png")), 0, T0))


def inside(point, box):
    x, y, w, h = box
    return x <= point[0] <= x + w and y <= point[1] <= y + h


def test_full_flow_from_home_enables_verifies_and_closes(tmp_path, fixtures_dir):
    task, ctx, dev = make(tmp_path, fx(fixtures_dir, "home", "alliance", "war_rally",
                                       "auto_join_locked", "auto_join_running", "home"))
    res = task.run(ctx)
    assert res.status == "ok", res.notes
    assert len(dev.taps) == 5
    enable = parsed(fixtures_dir, "auto_join_locked").rearm_button
    assert enable.name == "Enable"
    assert inside(dev.taps[3], enable.box)
    assert not (dev.taps[3][0] < 320 and 1050 <= dev.taps[3][1] <= 1140)  # Stop region
    close = parsed(fixtures_dir, "auto_join_running").close_x
    assert inside(dev.taps[4], close.box)
    assert abs(ctx.state.auto_join_expiry - (T0 + RUNNING)) < timedelta(seconds=1)
    assert res.next_due == ctx.state.auto_join_expiry - timedelta(minutes=60)


def test_running_with_plenty_left_only_closes(tmp_path, fixtures_dir):
    task, ctx, dev = make(tmp_path, fx(fixtures_dir, "auto_join_running", "home"))
    res = task.run(ctx)
    assert res.status == "ok"
    info = parsed(fixtures_dir, "auto_join_running")
    assert len(dev.taps) == 1 and inside(dev.taps[0], info.close_x.box)
    assert not inside(dev.taps[0], info.rearm_button.box)
    assert abs(ctx.state.auto_join_expiry - (T0 + RUNNING)) < timedelta(seconds=1)


def test_running_below_threshold_restarts_once_and_fails_if_unverified(tmp_path, fixtures_dir):
    # 7:59:48 is under a 9 h threshold; the countdown after Restart is still < 9 h - 15 min.
    task, ctx, dev = make(tmp_path, fx(fixtures_dir, "auto_join_running", "auto_join_running", "home"),
                          aj={"rearm_threshold_minutes": 540, "expected_full_hours": 9})
    res = task.run(ctx)
    assert res.status == "failed"
    info = parsed(fixtures_dir, "auto_join_running")
    assert info.rearm_button.name == "Restart"
    assert len(dev.taps) == 2  # one Restart, then close; no retry
    assert inside(dev.taps[0], info.rearm_button.box)
    assert inside(dev.taps[1], info.close_x.box)
    assert ctx.state.auto_join_expiry is not None  # what was read is recorded
    assert res.next_due is None


def test_dry_run_on_open_locked_dialog_reports_enable_and_taps_nothing(tmp_path, fixtures_dir):
    task, ctx, dev = make(tmp_path, fx(fixtures_dir, "auto_join_locked"), live=False)
    res = task.run(ctx)
    assert res.status == "dry_run_stopped"
    assert "Enable" in res.notes and "locked" in res.notes
    assert dev.taps == [] and dev.backs == 0


def test_dry_run_on_open_running_dialog_records_expiry(tmp_path, fixtures_dir):
    task, ctx, dev = make(tmp_path, fx(fixtures_dir, "auto_join_running"), live=False)
    res = task.run(ctx)
    assert res.status == "ok"
    assert dev.taps == []
    assert abs(ctx.state.auto_join_expiry - (T0 + RUNNING)) < timedelta(seconds=1)


def test_stop_button_is_never_tapped(tmp_path, fixtures_dir, monkeypatch):
    task, ctx, dev = make(tmp_path, fx(fixtures_dir, "auto_join_locked", "home"))
    real = screens.parse_auto_join(Frame(cv2.imread(str(fixtures_dir / "auto_join_locked.png")), 0, T0))
    monkeypatch.setattr(screens, "parse_auto_join", lambda frame: dataclasses.replace(
        real, rearm_button=dataclasses.replace(real.rearm_button, name="Stop")))
    res = task.run(ctx)
    assert res.status == "aborted" and "Stop" in res.notes
    assert not any(inside(t, real.rearm_button.box) for t in dev.taps)
    assert len(dev.taps) == 1  # only the close tap from ensure_home


def test_unreadable_countdown_taps_only_close(tmp_path, fixtures_dir, monkeypatch):
    task, ctx, dev = make(tmp_path, fx(fixtures_dir, "auto_join_running", "home"))
    real = parsed(fixtures_dir, "auto_join_running")
    monkeypatch.setattr(screens, "parse_auto_join", lambda frame: dataclasses.replace(
        real, state="unknown", remaining=None))
    res = task.run(ctx)
    assert res.status == "skipped"
    assert len(dev.taps) == 1 and inside(dev.taps[0], real.close_x.box)
    assert ctx.state.auto_join_expiry is None


def test_next_due_math(tmp_path):
    task, _, _ = make(tmp_path, [])
    st = State()
    assert task.next_due(st, T0) is None
    st.auto_join_expiry = T0 + timedelta(hours=8)
    assert task.next_due(st, T0) == T0 + timedelta(hours=7)
    task2, _, _ = make(tmp_path, [], aj={"rearm_threshold_minutes": 30})
    assert task2.next_due(st, T0) == T0 + timedelta(hours=7, minutes=30)


# ---- War screen shows the running state itself ---------------------------------------------
def spy(ctx):
    names = []
    real = ctx.gate.tap

    def tap(target, *, reason):
        out = real(target, reason=reason)
        if out.sent:
            names.append(target.name)
        return out

    ctx.gate.tap = tap
    return names


def war_box(fixtures_dir, name="war_rally_auto_joining"):
    return screens.find_auto_join_button(Frame(cv2.imread(str(fixtures_dir / f"{name}.png")), 0, T0)).box


def test_running_with_hours_left_needs_no_tap_besides_navigation(tmp_path, fixtures_dir):
    task, ctx, dev = make(tmp_path, fx(fixtures_dir, "home", "alliance", "war_rally_auto_joining",
                                       "alliance", "home"))
    names = spy(ctx)
    res = task.run(ctx)
    left = timedelta(hours=7, minutes=22, seconds=22)
    assert res.status == "ok" and "left running" in res.notes
    assert names == ["nav_alliance", "alliance_war_tile", "back_arrow", "back_arrow"]
    assert not any(inside(p, war_box(fixtures_dir)) for p in dev.taps)
    assert ctx.state.auto_join_expiry == T0 + left
    assert res.next_due == T0 + left - timedelta(minutes=60)


def test_running_below_threshold_opens_dialog_restarts_and_verifies(tmp_path, fixtures_dir):
    # 7:22:22 left on the War screen is under a 9 h threshold -> open dialog, tap Restart.
    task, ctx, dev = make(tmp_path, fx(fixtures_dir, "war_rally_auto_joining", "auto_join_running",
                                       "auto_join_running", "home"),
                          aj={"rearm_threshold_minutes": 540})
    names = spy(ctx)
    res = task.run(ctx)
    info = parsed(fixtures_dir, "auto_join_running")
    assert res.status == "ok", res.notes
    assert names == ["auto_join_button", "Restart", "dialog_close_x"]
    assert inside(dev.taps[0], war_box(fixtures_dir))
    assert inside(dev.taps[1], info.rearm_button.box) and info.rearm_button.name == "Restart"
    assert abs(ctx.state.auto_join_expiry - (T0 + RUNNING)) < timedelta(seconds=1)
    assert "re-armed via Restart" in res.notes


def test_running_with_30_minutes_left_restarts(tmp_path, fixtures_dir, monkeypatch):
    real = screens.parse_war_auto_join
    monkeypatch.setattr(screens, "parse_war_auto_join", lambda f: dataclasses.replace(
        real(f), remaining=timedelta(minutes=30)))
    task, ctx, dev = make(tmp_path, fx(fixtures_dir, "war_rally_auto_joining", "auto_join_running",
                                       "auto_join_running", "home"),
                          aj={"rearm_threshold_minutes": 60})
    names = spy(ctx)
    # the dialog is what decides: make it show 30 min before and a full countdown after
    real_dialog = screens.parse_auto_join
    calls = []

    def dialog(f):
        calls.append(f.id)
        info = real_dialog(f)
        return dataclasses.replace(info, remaining=timedelta(minutes=30)) if len(calls) == 1 else info

    monkeypatch.setattr(screens, "parse_auto_join", dialog)
    res = task.run(ctx)
    assert res.status == "ok", res.notes
    assert names == ["auto_join_button", "Restart", "dialog_close_x"]
    assert "Stop" not in names


def test_running_but_time_unreadable_taps_nothing_but_navigation(tmp_path, fixtures_dir, monkeypatch):
    real = screens.parse_war_auto_join
    monkeypatch.setattr(screens, "parse_war_auto_join", lambda f: dataclasses.replace(
        real(f), remaining=None))
    task, ctx, dev = make(tmp_path, fx(fixtures_dir, "war_rally_auto_joining", "alliance", "home"))
    names = spy(ctx)
    res = task.run(ctx)
    assert res.status == "skipped" and res.next_due is None
    assert names == ["back_arrow", "back_arrow"]  # War -> Alliance -> home
    assert ctx.state.auto_join_expiry is None


def test_button_reading_auto_join_is_off_and_opens_dialog_for_enable(tmp_path, fixtures_dir):
    task, ctx, dev = make(tmp_path, fx(fixtures_dir, "war_rally", "auto_join_locked",
                                       "auto_join_running", "home"))
    names = spy(ctx)
    res = task.run(ctx)
    assert res.status == "ok", res.notes
    assert names == ["auto_join_button", "Enable", "dialog_close_x"]


def test_dry_run_on_war_screen_running_far_from_expiry_taps_nothing(tmp_path, fixtures_dir):
    task, ctx, dev = make(tmp_path, fx(fixtures_dir, "war_rally_auto_joining"), live=False)
    res = task.run(ctx)
    assert dev.taps == [] and dev.backs == 0
    assert res.status in ("ok", "dry_run_stopped")
    assert ctx.state.auto_join_expiry == T0 + timedelta(hours=7, minutes=22, seconds=22)
