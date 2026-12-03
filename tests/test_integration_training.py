"""End-to-end flows on REAL images: real parsers, real navigation, real TapGate (live), a
FakeDevice that advances one frame per tap/back. Only ctx.sleep is replaced. The menu / training /
in-progress frames are DERIVED fixtures (approximate geometry)."""
import logging
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

import cv2
import pytest

from ksbot import screens as S
from ksbot.config import config_from_dict
from ksbot.device import FakeDevice, TapGate
from ksbot.model import Frame
from ksbot.runner import Runner
from ksbot.safety import Budget
from ksbot.state import State
from ksbot.tasks.base import Context, TaskResult
from ksbot.tasks.troop_training import TroopTrainingTask
from ksbot.vision import find_text, gem_icon_in_region, ocr

FIX = Path(__file__).parent / "fixtures"
DER = FIX / "derived"
T0 = datetime(2026, 12, 3, 12, 0, 0, tzinfo=timezone(timedelta(hours=10)))
FORBIDDEN = {"Upgrade", "Details", "Finish", "Speedups", "Use", "Replenish All"}

HOME, PANEL = FIX / "home.png", FIX / "home_panel_open.png"
MENU, TRAIN, PROG = (DER / f"{n}.png" for n in
                     ("building_menu_train", "training_screen_hand", "training_in_progress"))
HAPPY = [HOME, PANEL, MENU, TRAIN, PROG, HOME]


def build(tmp_path, frames, *, live=True):
    config = config_from_dict({"tasks": {"troop_training": {"enabled": True}}}, root=tmp_path)
    dev = FakeDevice(frames, advance_on_tap=True)
    gate = TapGate(dev, live=live, stop_file=tmp_path / "STOP", budget=Budget(100, 1000),
                   gem_check=gem_icon_in_region, shots_dir=tmp_path / "shots",
                   rng=random.Random(1), logger=logging.getLogger("test"))
    names, boxes = [], []
    real = gate.tap

    def tap(target, *, reason):
        out = real(target, reason=reason)
        if out.sent:
            names.append(target.name)
            boxes.append(target.box)
        return out

    gate.tap = tap
    ctx = Context(device=dev, gate=gate, config=config, state=State(),
                  log=logging.getLogger("test"), live=live, now=lambda: T0, sleep=lambda s: None,
                  rng=random.Random(2))
    return config, ctx, dev, gate, names, boxes


def inside(p, box):
    x, y, w, h = box
    return x <= p[0] <= x + w and y <= p[1] <= y + h


def test_happy_path_on_real_images(tmp_path):
    config, ctx, dev, gate, names, boxes = build(tmp_path, HAPPY)
    result = TroopTrainingTask(config).run(ctx)
    assert names[:4] == ["panel_open_tab", "queue_arrow", "Train", "Train"], (names, result)
    assert set(names[4:]) <= {"back_arrow", "panel_close_tab"}
    assert not FORBIDDEN & set(names)
    for p, b in zip(dev.taps, boxes):  # dev.taps holds sent taps only (BACK is counted apart)
        assert inside(p, b)
    st = ctx.state
    assert abs(st.training_end["infantry"] - (T0 + timedelta(hours=1, minutes=27, seconds=33))) <= timedelta(seconds=1)
    assert abs(st.training_end["cavalry"] - (T0 + timedelta(minutes=35, seconds=45))) <= timedelta(seconds=1)
    assert abs(st.training_end["archer"] - (T0 + timedelta(minutes=35, seconds=37))) <= timedelta(seconds=1)
    assert result.status == "ok" and st.training_idle == []


def _shortfall_image(tmp_path):
    base = cv2.imread(str(TRAIN))
    cell = find_text(ocr(base), r"^11\.5M/26,400$")[0].box
    x, y, w, h = cell
    img = base.copy()
    cv2.rectangle(img, (x - 4, y - 4), (x + w + 4, y + h + 4), (70, 70, 60), -1)
    cv2.putText(img, "11.5M/26,400", (x, y + h - 2), cv2.FONT_HERSHEY_SIMPLEX, 0.85,
                (60, 60, 255), 2, cv2.LINE_AA)  # red: unaffordable
    return img


def test_shortfall_on_real_image_taps_no_train_button(tmp_path):
    short = _shortfall_image(tmp_path)
    assert S.parse_training_screen(Frame(short, 1, T0)).shortfall is True
    config, ctx, dev, gate, names, boxes = build(tmp_path, [HOME, PANEL, MENU, short, HOME])
    result = TroopTrainingTask(config).run(ctx)
    assert names[:3] == ["panel_open_tab", "queue_arrow", "Train"], names
    assert names.count("Train") == 1  # the hex only
    assert set(names[3:]) <= {"back_arrow", "panel_close_tab"}
    assert not FORBIDDEN & set(names)
    assert result.status == "skipped" and ctx.state.training_idle == ["infantry"]


def test_native_training_screen_flow_taps_train_and_records_end_time(tmp_path):
    """Real native menu + real native training screen (tutorial hand over the label) + derived
    in-progress frame: the Train button is tapped inside the teal button (never Finish) and the
    countdown on the next screen becomes the end time."""
    menu = FIX / "building_menu_native_annotated.png"
    train = FIX / "training_screen_hand_native.png"
    config, ctx, dev, gate, names, boxes = build(tmp_path, [PANEL, menu, train, PROG, HOME])
    row = S.parse_troop_rows(dev.screenshot())[0]  # the idle infantry row's arrow
    assert TroopTrainingTask(config)._train_type(ctx, "archer", row) is True
    assert names[:3] == ["queue_arrow", "Train", "Train"], names
    assert not FORBIDDEN & set(names)
    x, y, w, h = boxes[2]
    assert 370 - 6 <= x and x + w <= 655 + 6 and not (x < 351)  # right of Finish, in the teal button
    assert inside(dev.taps[2], boxes[2]) and dev.taps[2][0] > 351
    assert abs(ctx.state.training_end["archer"] - (T0 + timedelta(hours=1, minutes=27, seconds=33)))         <= timedelta(seconds=1)


def test_dry_run_sends_nothing(tmp_path):
    config, ctx, dev, gate, names, boxes = build(tmp_path, HAPPY, live=False)
    result = TroopTrainingTask(config).run(ctx)
    assert result.status == "dry_run_stopped"
    assert dev.taps == [] and dev.backs == 0


# ---------------------------------------------------------------- runner, world map
class Probe:
    name = "probe"

    def __init__(self):
        self.runs = 0

    def next_due(self, state, now):
        return now

    def run(self, ctx):
        self.runs += 1
        return TaskResult("ok", None)


def run_cycle(tmp_path, frames):
    config = config_from_dict({}, root=tmp_path)
    dev = FakeDevice(frames, advance_on_tap=True)
    gate = TapGate(dev, live=True, stop_file=tmp_path / "STOP", budget=Budget(100, 1000),
                   gem_check=gem_icon_in_region, shots_dir=tmp_path / "shots", rng=random.Random(1))
    sent = []
    real = gate.tap

    def tap(target, *, reason):
        out = real(target, reason=reason)
        if out.sent:
            sent.append(target)
        return out

    gate.tap = tap
    probe = Probe()
    r = Runner(config, dev, gate, [probe], State(), screens=S, budget=Budget(100, 1000), live=True,
               now=lambda: T0, sleep=lambda s: None, rng=random.Random(2))
    r.run_cycle()
    return dev, sent, probe


def test_world_map_cycle_taps_town_button_once_then_runs_task(tmp_path):
    dev, sent, probe = run_cycle(tmp_path, [FIX / "world_map.png", HOME])
    assert [t.name for t in sent] == ["world_town_button"]
    assert len(dev.taps) == 1 and inside(dev.taps[0], sent[0].box)
    assert dev.taps[0][0] > 360 and dev.taps[0][1] > 1000  # bottom right
    assert probe.runs == 1


def test_already_home_cycle_taps_nothing(tmp_path):
    dev, sent, probe = run_cycle(tmp_path, [HOME])
    assert dev.taps == [] and dev.backs == 0 and probe.runs == 1
