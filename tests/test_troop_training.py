import logging
import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from ksbot import device as device_mod
from ksbot import screens
from ksbot.config import config_from_dict
from ksbot.device import FakeDevice, TapGate
from ksbot.model import Target
from ksbot.safety import Budget
from ksbot.screens import Screen
from ksbot.state import State
from ksbot.tasks import build_tasks
from ksbot.tasks.base import Context
from ksbot.tasks.troop_training import TroopTrainingTask

T0 = datetime(2026, 12, 3, 12, 0, 0, tzinfo=timezone(timedelta(hours=10)))
FALLBACK = timedelta(minutes=30)
REMAINING = timedelta(hours=1, minutes=27, seconds=33)


# ---- local stand-ins for the screens.py API (the real ones are duck-typed identically) ----
@dataclass
class TroopRow:
    index: int
    troop: str
    state: str
    label: str = ""
    remaining: timedelta | None = None
    arrow: Target | None = None
    check: Target | None = None


@dataclass
class BuildingMenu:
    title: str
    train_button: Target | None


@dataclass
class Requirement:
    name: str
    have: int
    need: int
    ok: bool


@dataclass
class TrainingInfo:
    title: str
    troop: str
    costs: list = field(default_factory=list)
    shortfall: bool = False
    train_button: Target | None = None
    train_duration: timedelta | None = None
    quantity: int | None = 220
    label_seen: bool = True
    back_arrow: Target | None = None


@dataclass
class TrainingProgress:
    title: str
    troop: str
    remaining: timedelta | None
    detail: str = ""
    back_arrow: Target | None = None


class FakeScreen:
    def __init__(self, name):
        self.name = name

    def __repr__(self):
        return f"<FakeScreen {self.name}>"


def blank(mark=0):
    img = np.zeros((1280, 720, 3), np.uint8)
    img[0, 0, 0] = mark
    return img


def frames(*marks):
    return [blank(m) for m in marks]


def mark(frame):
    return int(frame.image[0, 0, 0])


def inside(point, box):
    x, y, w, h = box
    return x <= point[0] <= x + w and y <= point[1] <= y + h


def nav(frame, name, box):
    return Target("nav", name, box, frame.id)


def btn(frame, name, box):
    return Target("button", name, box, frame.id, (name,))


HOME, UNKNOWN, GET_MORE = 10, 50, 40
MENU, TRAIN, TRAIN_SHORT, PROG = 70, 71, 72, 73
# panel marks -> (infantry, cavalry, archer) states
PANELS = {
    20: ("idle", "busy", "busy"),
    21: ("completed", "busy", "busy"),
    22: ("busy", "busy", "busy"),
    23: ("idle", "idle", "idle"),
    24: ("busy", "idle", "idle"),
    25: ("busy", "busy", "idle"),
    26: ("busy", "idle", "busy"),
    27: ("idle", "unknown", "busy"),
    28: ("completed", "busy", "busy"),  # real-parser shape: tick button (check), no arrow
}
SCREEN_NAME = {HOME: "HOME", UNKNOWN: "UNKNOWN", GET_MORE: "GET_MORE", MENU: "BUILDING_MENU",
               TRAIN: "TRAINING", TRAIN_SHORT: "TRAINING", PROG: "TRAINING_IN_PROGRESS",
               **{m: "HOME_PANEL_OPEN" for m in PANELS}}
BOX_ARROW = lambda i: (382, 353 + 73 * i, 46, 50)  # noqa: E731
BOX_HEX = (300, 700, 120, 100)
BOX_TRAIN = (200, 1000, 300, 90)
BOX_BUILDING = (280, 510, 120, 110)
TYPES = ("infantry", "cavalry", "archer")


def install(monkeypatch, *, hex_button=None, training=None, progress=None, bubble=False):
    """Monkeypatch the screens API. Optional factories (frame -> value) override the defaults."""
    for name in ("BUILDING_MENU", "TRAINING", "TRAINING_IN_PROGRESS"):
        if not hasattr(Screen, name):  # until screens.py has them
            monkeypatch.setattr(Screen, name, FakeScreen(name), raising=False)
    # safety.py will carry "Train"; until then allow it in tests only
    monkeypatch.setattr(device_mod, "BUTTON_ALLOWLIST",
                        device_mod.BUTTON_ALLOWLIST | {"Train"})
    monkeypatch.setattr(screens, "identify", lambda f: getattr(Screen, SCREEN_NAME[mark(f)]))

    def rows(f):
        out = []
        for i, (troop, st) in enumerate(zip(TYPES, PANELS[mark(f)])):
            tick = st == "completed" and mark(f) == 28
            row = TroopRow(i, troop, st, st.title(), REMAINING * (i + 1) if st == "busy" else None,
                           None if tick else nav(f, "queue_arrow", BOX_ARROW(i)))
            row.check = nav(f, "queue_check", BOX_ARROW(i)) if tick else None
            out.append(row)
        return out

    def menu(f):
        return BuildingMenu("Barracks", hex_button(f) if hex_button else btn(f, "Train", BOX_HEX))

    def tinfo(f):
        if training:
            return training(f)
        return TrainingInfo("Veteran Infantry", "infantry", [Requirement("food", 900, 500, True)],
                            False, btn(f, "Train", BOX_TRAIN), timedelta(hours=1, minutes=27, seconds=37),
                            220, True, nav(f, "back_arrow", (10, 10, 60, 60)))

    def prog(f):
        if progress:
            return progress(f)
        return TrainingProgress("Veteran Infantry", "infantry", REMAINING, "Training 220",
                                nav(f, "back_arrow", (10, 10, 60, 60)))

    monkeypatch.setattr(screens, "parse_building_at_camera", lambda f, after_tap=False: nav(
        f, "building_at_camera", BOX_BUILDING) if bubble and after_tap and mark(f) == HOME else None,
        raising=False)
    monkeypatch.setattr(screens, "parse_troop_rows", rows, raising=False)
    monkeypatch.setattr(screens, "parse_building_menu", menu, raising=False)
    monkeypatch.setattr(screens, "parse_training_screen", tinfo, raising=False)
    monkeypatch.setattr(screens, "parse_training_in_progress", prog, raising=False)
    monkeypatch.setattr(screens, "parse_building_queue", lambda f: [object()])  # "queue visible"
    monkeypatch.setattr(screens, "find_panel_open_tab", lambda f: nav(f, "panel_open_tab", (0, 500, 32, 100)))
    monkeypatch.setattr(screens, "find_panel_close_tab", lambda f: nav(f, "panel_close_tab", (449, 500, 32, 100)))
    monkeypatch.setattr(screens, "find_town_tab", lambda f: nav(f, "panel_town_tab", (16, 244, 130, 50)))
    monkeypatch.setattr(screens, "find_dialog_close_x", lambda f: nav(f, "dialog_close_x", (650, 126, 36, 36)))
    monkeypatch.setattr(screens, "find_back_arrow", lambda f: nav(f, "back_arrow", (10, 10, 60, 60)))


def make(tmp_path, marks, *, live=True, cfg=None, state=None):
    config = config_from_dict(cfg or {}, root=tmp_path)
    dev = FakeDevice(frames(*marks), advance_on_tap=True)
    gate = TapGate(dev, live=live, stop_file=tmp_path / "STOP", budget=Budget(100, 1000),
                   gem_check=lambda img, box: False, shots_dir=tmp_path / "shots",
                   rng=random.Random(1))
    ctx = Context(device=dev, gate=gate, config=config, state=state or State(),
                  log=logging.getLogger("test"), live=live, now=lambda: T0, sleep=lambda s: None,
                  rng=random.Random(2))
    names = []
    real = gate.tap

    def tap(target, *, reason):
        out = real(target, reason=reason)
        if out.sent:
            names.append(target.name)
        return out

    gate.tap = tap
    return TroopTrainingTask(config), ctx, dev, names


def only_exit_after(names, n):
    """Everything after the first n taps is exit navigation, never a button."""
    return set(names[n:]) <= {"back_arrow", "dialog_close_x", "panel_close_tab"}


# ------------------------------------------------------------------ next_due
def test_next_due_never_ran_is_now_even_with_end_times():
    task = TroopTrainingTask(config_from_dict({}))
    s = State()
    s.training_end["infantry"] = T0 + timedelta(hours=2)
    assert task.next_due(s, T0) == T0


def test_next_due_unknown_is_none_and_earliest_end_wins():
    task = TroopTrainingTask(config_from_dict({}))
    s = State()
    s.task("troop_training").last_run = T0
    assert task.next_due(s, T0) is None
    s.training_end = {"infantry": T0 + timedelta(hours=2), "archer": T0 + timedelta(minutes=40)}
    assert task.next_due(s, T0) == T0 + timedelta(minutes=40)


def test_next_due_idle_uses_fallback_not_hammering():
    task = TroopTrainingTask(config_from_dict({}))
    s = State()
    s.training_idle = ["cavalry"]
    assert task.next_due(s, T0) == T0  # never ran
    s.task("troop_training").last_run = T0
    assert task.next_due(s, T0 + timedelta(minutes=5)) == T0 + FALLBACK
    s.training_end["infantry"] = T0 + timedelta(minutes=10)
    assert task.next_due(s, T0) == T0 + timedelta(minutes=10)


def test_next_due_ignores_disabled_types():
    task = TroopTrainingTask(config_from_dict({"tasks": {"troop_training": {"cavalry": False}}}))
    s = State()
    s.task("troop_training").last_run = T0
    s.training_end = {"cavalry": T0 + timedelta(minutes=1), "archer": T0 + timedelta(hours=1)}
    s.training_idle = ["cavalry"]
    assert task.next_due(s, T0) == T0 + timedelta(hours=1)


# ------------------------------------------------------------------ registry
def test_registry_order_and_default_on():
    assert [t.name for t in build_tasks(config_from_dict({}))] == [
        "construction", "troop_training", "tech_research", "auto_join"]
    off = config_from_dict({"tasks": {"troop_training": {"enabled": False}}})
    assert [t.name for t in build_tasks(off)] == ["construction", "tech_research", "auto_join"]


# ------------------------------------------------------------------ flows
def test_happy_path_taps_in_order_and_records_end_time(tmp_path, monkeypatch):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, [HOME, 20, MENU, TRAIN, PROG, HOME])
    result = task.run(ctx)
    assert names[:4] == ["panel_open_tab", "queue_arrow", "Train", "Train"]
    assert only_exit_after(names, 4)
    assert inside(dev.taps[1], BOX_ARROW(0))
    assert inside(dev.taps[2], BOX_HEX)
    assert inside(dev.taps[3], BOX_TRAIN)
    assert ctx.state.training_end["infantry"] == T0 + REMAINING
    assert ctx.state.training_end["cavalry"] == T0 + REMAINING * 2  # recorded from the panel
    assert ctx.state.training_idle == []
    assert result.status == "ok" and result.next_due == T0 + REMAINING


def test_completed_row_is_filled_like_idle(tmp_path, monkeypatch):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, [HOME, 21, MENU, TRAIN, PROG, HOME])
    result = task.run(ctx)
    assert names[:4] == ["panel_open_tab", "queue_arrow", "Train", "Train"]
    assert ctx.state.training_end["infantry"] == T0 + REMAINING
    assert result.status == "ok"


def test_busy_rows_are_skipped(tmp_path, monkeypatch):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, [HOME, 22, HOME])
    result = task.run(ctx)
    assert names == ["panel_open_tab", "panel_close_tab"]
    assert result.status == "ok" and result.next_due == T0 + REMAINING


def test_disabled_type_is_skipped(tmp_path, monkeypatch):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, [HOME, 24, HOME],
                                 cfg={"tasks": {"troop_training": {"cavalry": False, "archer": False}}})
    result = task.run(ctx)
    assert "queue_arrow" not in names
    assert ctx.state.training_idle == []
    assert result.status == "ok"


def test_unknown_state_row_is_not_touched(tmp_path, monkeypatch):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, [HOME, 27, MENU, TRAIN, PROG, HOME],
                                 cfg={"tasks": {"troop_training": {"infantry": False}}})
    result = task.run(ctx)
    assert "queue_arrow" not in names
    assert result.status == "ok"


def test_no_rows_is_a_failure(tmp_path, monkeypatch):
    install(monkeypatch)
    monkeypatch.setattr(screens, "parse_troop_rows", lambda f: [], raising=False)
    task, ctx, dev, names = make(tmp_path, [HOME, 20, HOME])
    assert task.run(ctx).status == "failed"
    assert "queue_arrow" not in names


def test_all_types_disabled_does_nothing(tmp_path, monkeypatch):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, [HOME],
                                 cfg={"tasks": {"troop_training": {"infantry": False, "cavalry": False,
                                                                   "archer": False}}})
    assert task.run(ctx).status == "skipped"
    assert names == [] and dev.taps == []


def test_all_three_idle_filled_in_order(tmp_path, monkeypatch):
    install(monkeypatch)
    current = {}
    ends = {"infantry": REMAINING, "cavalry": REMAINING * 2, "archer": REMAINING * 3}

    def tinfo(f):
        return TrainingInfo("T", current["t"], [Requirement("food", 9, 5, True)], False,
                            btn(f, "Train", BOX_TRAIN), timedelta(hours=1), 100, True, None)

    # the training/progress parsers answer for whichever type the last building menu belonged to
    seq = ["infantry", "cavalry", "archer"]
    state = {"i": -1}
    real_menu = screens.parse_building_menu

    def menu(f):
        state["i"] += 1
        current["t"] = seq[state["i"]]
        return real_menu(f)

    monkeypatch.setattr(screens, "parse_building_menu", menu, raising=False)
    monkeypatch.setattr(screens, "parse_training_screen", tinfo, raising=False)
    monkeypatch.setattr(screens, "parse_training_in_progress",
                        lambda f: TrainingProgress("T", current["t"], ends[current["t"]]), raising=False)
    task, ctx, dev, names = make(tmp_path, [HOME, 23, MENU, TRAIN, PROG, HOME,
                                            24, MENU, TRAIN, PROG, HOME,
                                            25, MENU, TRAIN, PROG, HOME])
    result = task.run(ctx)
    trains = [n for n in names if n in ("Train", "queue_arrow")]
    assert trains == ["queue_arrow", "Train", "Train"] * 3
    arrows = [p for p, n in zip(dev.taps, names) if n == "queue_arrow"]
    assert [inside(arrows[i], BOX_ARROW(i)) for i in range(3)] == [True, True, True]
    assert ctx.state.training_end == {t: T0 + ends[t] for t in TYPES}
    assert ctx.state.training_idle == [] and result.status == "ok"


def test_shortfall_taps_no_train_button_and_keeps_type_idle(tmp_path, monkeypatch):
    short = lambda f: TrainingInfo("Veteran Infantry", "infantry", [Requirement("food", 10, 500, False)],  # noqa: E731
                                   True, btn(f, "Train", BOX_TRAIN), timedelta(hours=1), 220)
    install(monkeypatch, training=short)
    task, ctx, dev, names = make(tmp_path, [HOME, 20, MENU, TRAIN_SHORT, HOME])
    result = task.run(ctx)
    assert names[:3] == ["panel_open_tab", "queue_arrow", "Train"]  # only the floating menu's hex
    assert names.count("Train") == 1 and only_exit_after(names, 3)
    assert not any(inside(p, BOX_TRAIN) for p in dev.taps)
    assert dev.backs + sum(n in ("back_arrow",) for n in names) >= 1
    assert result.status == "skipped"
    assert ctx.state.training_idle == ["infantry"]
    assert result.next_due == T0 + FALLBACK


@pytest.mark.parametrize("why", ["mismatch", "no_costs", "qty0", "no_button", "unparsed"])
def test_unsafe_training_screen_never_taps_train(tmp_path, monkeypatch, why):
    def tinfo(f):
        if why == "unparsed":
            return None
        kw = dict(title="X", troop="infantry", costs=[Requirement("food", 9, 5, True)],
                  shortfall=False, train_button=btn(f, "Train", BOX_TRAIN),
                  train_duration=timedelta(hours=1), quantity=10)
        if why == "mismatch":
            kw["troop"] = "archer"
        elif why == "no_costs":
            kw["costs"] = []
        elif why == "qty0":
            kw["quantity"] = 0
        elif why == "no_button":
            kw["train_button"] = None
        return TrainingInfo(**kw)

    install(monkeypatch, training=tinfo)
    task, ctx, dev, names = make(tmp_path, [HOME, 20, MENU, TRAIN, HOME])
    result = task.run(ctx)
    assert names.count("Train") == 1 and only_exit_after(names, 3)
    assert not any(inside(p, BOX_TRAIN) for p in dev.taps)
    assert "infantry" not in ctx.state.training_end or ctx.state.training_end["infantry"] != T0 + REMAINING
    assert result.status == "skipped" and ctx.state.training_idle == ["infantry"]


def test_building_menu_without_train_button_taps_nothing_more(tmp_path, monkeypatch):
    install(monkeypatch, hex_button=lambda f: None)
    task, ctx, dev, names = make(tmp_path, [HOME, 20, MENU, HOME])
    result = task.run(ctx)
    assert names == ["panel_open_tab", "queue_arrow"]
    assert result.status == "skipped"


@pytest.mark.parametrize("after_hex", [UNKNOWN, GET_MORE])
def test_unexpected_screen_after_hex_touches_only_navigation(tmp_path, monkeypatch, after_hex):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, [HOME, 20, MENU, after_hex, HOME])
    result = task.run(ctx)
    assert names[:3] == ["panel_open_tab", "queue_arrow", "Train"]
    assert only_exit_after(names, 3)
    assert result.status == "skipped"


@pytest.mark.parametrize("after_train", [UNKNOWN, GET_MORE])
def test_unexpected_screen_after_train_touches_only_navigation(tmp_path, monkeypatch, after_train):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, [HOME, 20, MENU, TRAIN, after_train, HOME])
    result = task.run(ctx)
    assert names[:4] == ["panel_open_tab", "queue_arrow", "Train", "Train"]
    assert only_exit_after(names, 4)
    assert result.status == "skipped"
    assert "infantry" not in ctx.state.training_end


@pytest.mark.parametrize("bad", ["Upgrade", "Details", "Finish", "Speedups", "Use", "Replenish All"])
def test_buggy_parser_hex_button_is_refused(tmp_path, monkeypatch, bad):
    box = (300, 700, 120, 100)
    install(monkeypatch, hex_button=lambda f: btn(f, bad, box))
    task, ctx, dev, names = make(tmp_path, [HOME, 20, MENU, HOME])
    result = task.run(ctx)
    assert bad not in names and not any(inside(p, box) for p in dev.taps)
    assert result.status == "aborted" and "refused" in result.notes


@pytest.mark.parametrize("bad", ["Upgrade", "Details", "Finish", "Speedups", "Use", "Replenish All"])
def test_buggy_parser_training_button_is_refused(tmp_path, monkeypatch, bad):
    box = (200, 1000, 300, 90)
    install(monkeypatch, training=lambda f: TrainingInfo(
        "X", "infantry", [Requirement("food", 9, 5, True)], False, btn(f, bad, box),
        timedelta(hours=1), 10))
    task, ctx, dev, names = make(tmp_path, [HOME, 20, MENU, TRAIN, HOME])
    result = task.run(ctx)
    assert bad not in names and not any(inside(p, box) for p in dev.taps)
    assert names.count("Train") == 1  # the hex only
    assert result.status == "aborted" and "refused" in result.notes


def test_already_training_after_hex_records_end_without_train_tap(tmp_path, monkeypatch):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, [HOME, 20, MENU, PROG, HOME])
    result = task.run(ctx)
    assert names[:3] == ["panel_open_tab", "queue_arrow", "Train"] and only_exit_after(names, 3)
    assert ctx.state.training_end["infantry"] == T0 + REMAINING
    assert result.status == "ok"


def test_countdown_unread_falls_back_to_button_duration(tmp_path, monkeypatch):
    install(monkeypatch, progress=lambda f: TrainingProgress("X", "infantry", None))
    task, ctx, dev, names = make(tmp_path, [HOME, 20, MENU, TRAIN, PROG, HOME])
    task.run(ctx)
    assert ctx.state.training_end["infantry"] == T0 + timedelta(hours=1, minutes=27, seconds=37)


def test_max_attempts_rereads_panel_and_retries(tmp_path, monkeypatch):
    short = lambda f: TrainingInfo("X", "infantry", [Requirement("food", 1, 5, False)],  # noqa: E731
                                   True, btn(f, "Train", BOX_TRAIN), None, 10)
    install(monkeypatch, training=short)
    task, ctx, dev, names = make(tmp_path, [HOME, 20, MENU, TRAIN_SHORT, HOME, 20, MENU, TRAIN_SHORT, HOME],
                                 cfg={"tasks": {"troop_training": {"max_attempts_per_type": 2}}})
    result = task.run(ctx)
    assert names.count("queue_arrow") == 2 and names.count("Train") == 2  # two hexes, no Train button
    assert result.status == "skipped"


# ------------------------------------------------------------------ dry-run
def test_dry_run_stops_at_first_simulated_tap(tmp_path, monkeypatch):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, [20], live=False)  # panel already open
    result = task.run(ctx)
    assert result.status == "dry_run_stopped" and "queue_arrow" in result.notes
    assert dev.taps == [] and dev.backs == 0 and names == []
    assert ctx.state.training_end["cavalry"] == T0 + REMAINING * 2  # reading still recorded


def test_dry_run_from_home_stops_before_any_tap(tmp_path, monkeypatch):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, [HOME, 20], live=False)
    result = task.run(ctx)
    assert result.status == "dry_run_stopped" and "panel_open_tab" in result.notes
    assert dev.taps == [] and dev.backs == 0


# ------------------------------------------------------- Completed rows (tick button)
def test_completed_collect_then_row_idle_then_arrow_and_train(tmp_path, monkeypatch):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, [HOME, 28, 20, MENU, TRAIN, PROG, HOME])
    result = task.run(ctx)
    assert names[:5] == ["panel_open_tab", "queue_check", "queue_arrow", "Train", "Train"]
    assert names.count("queue_check") == 1 and only_exit_after(names, 5)
    assert inside(dev.taps[1], BOX_ARROW(0)) and inside(dev.taps[2], BOX_ARROW(0))
    assert ctx.state.training_end["infantry"] == T0 + REMAINING
    assert result.status == "ok"


def test_completed_collect_navigates_straight_to_building_menu(tmp_path, monkeypatch):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, [HOME, 28, MENU, TRAIN, PROG, HOME])
    result = task.run(ctx)
    assert names[:4] == ["panel_open_tab", "queue_check", "Train", "Train"]
    assert "queue_arrow" not in names[:4] and only_exit_after(names, 4)
    assert ctx.state.training_end["infantry"] == T0 + REMAINING and result.status == "ok"


def test_completed_still_completed_after_tap_is_not_tapped_twice(tmp_path, monkeypatch):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, [HOME, 28, 28, HOME, 28, 28, 28, 28, HOME], cfg={
        "tasks": {"troop_training": {"cavalry": False, "archer": False, "max_attempts_per_type": 3}}})
    result = task.run(ctx)
    assert names.count("queue_check") == 1 and "Train" not in names
    assert result.status == "skipped" and set(names) <= {"panel_open_tab", "queue_check", "panel_close_tab"}


@pytest.mark.parametrize("after", [UNKNOWN, GET_MORE])
def test_completed_unrecognised_screen_after_tap_backs_out(tmp_path, monkeypatch, after):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, [HOME, 28, after, HOME])
    result = task.run(ctx)
    assert names[:2] == ["panel_open_tab", "queue_check"] and only_exit_after(names, 2)
    assert "Train" not in names and result.status == "skipped"


# ---------------------------------------------------------- real native fixture
def test_real_completed_panel_finds_tick_buttons_only_on_completed_rows(tmp_path):
    import cv2
    from ksbot.model import Frame
    from ksbot.vision import boxes_overlap, gem_icon_in_region
    f = Frame(cv2.imread(str(__import__("pathlib").Path(__file__).parent / "fixtures"
                           / "panel_troops_completed_native.png")), 1, T0)
    rows = {r.troop: r for r in screens.parse_troop_rows(f)}
    assert [rows[t].state for t in TYPES] == ["completed", "completed", "busy"]
    for troop, cy in (("infantry", 564), ("cavalry", 637)):
        c = rows[troop].check
        assert c is not None and (c.kind, c.name, c.frame_id) == ("nav", "queue_check", f.id)
        assert abs(c.center[0] - 405) <= 10 and abs(c.center[1] - cy) <= 10
        assert rows[troop].arrow is None
    assert rows["archer"].check is None and rows["archer"].arrow is not None
    assert not boxes_overlap(rows["infantry"].check.box, rows["cavalry"].check.box)
    dev = FakeDevice([f.image])
    gate = TapGate(dev, live=True, stop_file=tmp_path / "STOP", budget=Budget(100, 1000),
                   gem_check=gem_icon_in_region, shots_dir=tmp_path / "shots",
                   rng=random.Random(1))
    fr = dev.screenshot()
    for troop in ("infantry", "cavalry"):
        c = {r.troop: r for r in screens.parse_troop_rows(fr)}[troop].check
        assert gate.tap(c, reason="test").refused is None
        assert inside(dev.taps[-1], c.box)
    # Offered only on rows reading Completed: none on a panel with no Completed rows
    idle = Frame(cv2.imread(str(__import__("pathlib").Path(__file__).parent / "fixtures"
                              / "home_panel_open.png")), 2, T0)
    assert all(r.check is None for r in screens.parse_troop_rows(idle))


def test_troop_training_never_taps_the_menu_upgrade_hex(tmp_path, monkeypatch):
    from ksbot.navigation import NavigationError
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, [HOME])
    for target in (Target("nav", "menu_upgrade_hex", (325, 724, 72, 72), 1, ("Upgrade",)),
                   Target("nav", "dismiss_hand", (325, 724, 72, 72), 1),
                   Target("nav", "reconnect_button", (325, 724, 72, 72), 1, ("Reconnect",)),
                   Target("button", "Upgrade", (325, 724, 72, 72), 1, ("Upgrade",)),
                   Target("button", "Heal", (325, 724, 72, 72), 1, ("Heal",)),
                   Target("button", "Details", (325, 724, 72, 72), 1, ("Details",))):
        with pytest.raises(NavigationError):
            task._tap(ctx, target, "test")
    assert dev.taps == []


# ------------------------------------------------------------------ finished-training bubble
def test_tick_then_city_view_taps_the_building_once_then_trains(tmp_path, monkeypatch):
    install(monkeypatch, bubble=True)
    task, ctx, dev, names = make(tmp_path, [HOME, 28, HOME, 20, MENU, TRAIN, PROG, HOME])
    result = task.run(ctx)
    assert names[:6] == ["panel_open_tab", "queue_check", "building_at_camera", "queue_arrow",
                         "Train", "Train"]
    assert inside(dev.taps[2], BOX_BUILDING)
    assert result.status == "ok" and ctx.state.training_end["infantry"] == T0 + REMAINING


def test_tick_then_building_tap_opens_the_menu_and_only_train_is_tapped(tmp_path, monkeypatch):
    install(monkeypatch, bubble=True)
    task, ctx, dev, names = make(tmp_path, [HOME, 28, HOME, MENU, TRAIN, PROG, HOME])
    result = task.run(ctx)
    assert names[:5] == ["panel_open_tab", "queue_check", "building_at_camera", "Train", "Train"]
    assert not {"menu_upgrade_hex", "Upgrade", "Details", "Heal"} & set(names)
    assert result.status == "ok"


def test_menu_after_collect_never_allows_the_upgrade_hex(tmp_path, monkeypatch):
    install(monkeypatch, bubble=True,
            hex_button=lambda f: Target("nav", "menu_upgrade_hex", BOX_HEX, f.id, ("Upgrade",)))
    task, ctx, dev, names = make(tmp_path, [HOME, 28, HOME, MENU, HOME, HOME, HOME])
    task.run(ctx)
    assert "menu_upgrade_hex" not in names and dev.taps[-1] is not None
    assert names.count("building_at_camera") == 1


def test_still_completed_after_collect_aborts_without_a_second_building_tap(tmp_path, monkeypatch):
    install(monkeypatch, bubble=True)
    task, ctx, dev, names = make(tmp_path, [HOME, 28, HOME, HOME, 28, 28, HOME, HOME])
    result = task.run(ctx)
    assert names.count("building_at_camera") == 1 and "queue_arrow" not in names
    assert "Train" not in names and result.status == "skipped"


def test_no_building_tap_without_a_bubble_target(tmp_path, monkeypatch):
    install(monkeypatch, bubble=False)
    task, ctx, dev, names = make(tmp_path, [HOME, 28, HOME, 28, 28, HOME, HOME])
    task.run(ctx)
    assert "building_at_camera" not in names
