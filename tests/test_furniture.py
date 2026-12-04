"""House-style building sheet: no teal header Upgrade, a "%" bar, and a furniture item with a teal
body Upgrade. The user chose to upgrade the furniture (construction only). Traps: the Mill sheet's
GREY Workbench Upgrade, and sheets that have a teal header Upgrade."""
import logging
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

import cv2
import pytest

from ksbot import screens as S
from ksbot.config import config_from_dict
from ksbot.device import FakeDevice, TapGate
from ksbot.model import Frame, Target
from ksbot.navigation import NavigationError
from ksbot.safety import NAV_TARGETS, Budget
from ksbot.screens import Screen
from ksbot.state import State
from ksbot.tasks.base import Context
from ksbot.tasks.construction import ConstructionTask
from ksbot.tasks.tech_research import TechResearchTask
from ksbot.tasks.troop_training import TroopTrainingTask
from ksbot.vision import gem_icon_in_region

FIX = Path(__file__).parent / "fixtures"
T0 = datetime(2026, 12, 4, 12, 0, 0, tzinfo=timezone(timedelta(hours=10)))
HOUSE = "house_sheet_furniture_native"


def img(name):
    im = cv2.imread(str(FIX / f"{name}.png"))
    assert im is not None, name
    return im


def fr(name, fid=1):
    return Frame(img(name), fid, T0)


def inside(point, box):
    x, y, w, h = box
    return x <= point[0] <= x + w and y <= point[1] <= y + h


def make(tmp_path, names, *, cfg=None, state=None, real_gem=False):
    config = config_from_dict({"tasks": {"construction": cfg or {}}}, root=tmp_path)
    dev = FakeDevice([img(n) for n in names], advance_on_tap=True)
    gate = TapGate(dev, live=True, stop_file=tmp_path / "STOP", budget=Budget(100, 1000),
                   gem_check=gem_icon_in_region if real_gem else (lambda i, b: False),
                   shots_dir=tmp_path / "shots", rng=random.Random(1))
    ctx = Context(device=dev, gate=gate, config=config, state=state or State(),
                  log=logging.getLogger("test"), live=True, now=lambda: T0, sleep=lambda s: None,
                  rng=random.Random(2))
    sent = []
    real = gate.tap

    def tap(target, *, reason):
        out = real(target, reason=reason)
        if out.sent:
            sent.append(target.name)
        return out

    gate.tap = tap
    return ConstructionTask(config), ctx, dev, sent


# ------------------------------------------------------------------ parser


def test_house_sheet_offers_the_teal_body_upgrade_only():
    f = fr(HOUSE)
    t = S.parse_furniture_upgrade(f)
    assert t.kind == "nav" and t.name == "furniture_upgrade" and t.texts == ("Upgrade",)
    x, y, w, h = t.box
    assert x >= 500 and 600 <= y <= 640 and y + h <= 725  # the button beside "Bunk Bed", not the grid below
    hsv = cv2.cvtColor(f.image[y:y + h, x:x + w], cv2.COLOR_BGR2HSV)
    assert ((hsv[..., 0] >= 80) & (hsv[..., 0] <= 100)).mean() > 0.35
    assert S.furniture_upgrade_seconds(f) == 60
    assert S.parse_building_info(f) is None  # no header Upgrade: the normal path has nothing


@pytest.mark.parametrize("name", ["building_info_sheet_hand_mill", "building_info_sheet"])
def test_sheets_with_a_teal_header_upgrade_never_offer_the_furniture_button(name):
    f = fr(name)
    assert S.parse_building_info(f).upgrade_button is not None
    assert S.parse_furniture_upgrade(f) is None


def test_mill_workbench_grey_upgrade_is_never_a_target():
    # also when the header button is hidden: grey body button => never offered
    im = img("building_info_sheet_hand_mill").copy()
    im[505:560, 520:705] = im[560, 300]  # paint the header button out
    cv2.putText(im, "0%", (590, 545), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (255, 255, 255), 2)
    assert S.parse_furniture_upgrade(Frame(im, 1, T0)) is None


def test_every_other_fixture_offers_no_furniture_upgrade():
    for p in sorted(FIX.glob("*.png")):
        if p.stem == HOUSE:
            continue
        assert S.parse_furniture_upgrade(Frame(cv2.imread(str(p)), 1, T0)) is None, p.name


def _house(mutate):
    im = img(HOUSE).copy()
    mutate(im)
    return Frame(im, 1, T0)


def test_grey_body_button_not_offered():
    def grey(im):
        x, y, w, h = S.parse_furniture_upgrade(fr(HOUSE)).box
        im[y:y + h, x:x + w] = (120, 120, 120)
        cv2.putText(im, "Upgrade", (x + 20, y + 30), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 255), 2)
        cv2.putText(im, "72.3K/100", (x + 20, y + 70), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 255), 2)
    assert S.parse_furniture_upgrade(_house(grey)) is None


def test_short_cost_not_offered():
    def short(im):
        x, y, w, h = S.parse_furniture_upgrade(fr(HOUSE)).box
        teal = im[y + 5, x + 5].copy()
        im[y + 48:y + h - 6, x + 30:x + w - 6] = teal
        cv2.putText(im, "50/100", (x + 40, y + 74), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 255), 2)
    assert S.parse_furniture_upgrade(_house(short)) is None


def test_no_percent_bar_means_no_offer():
    def nobar(im):
        im[510:560, 520:705] = im[600, 400]
    assert S.parse_furniture_upgrade(_house(nobar)) is None


def test_gate_accepts_the_resource_cost_button_inside_the_box_far_from_the_grid(tmp_path):
    dev = FakeDevice([img(HOUSE)])
    gate = TapGate(dev, live=True, stop_file=tmp_path / "STOP", budget=Budget(100, 1000),
                   gem_check=gem_icon_in_region, shots_dir=tmp_path / "s", rng=random.Random(1))
    f = dev.screenshot()
    t = S.parse_furniture_upgrade(f)
    out = gate.tap(t, reason="test")
    assert out.refused is None, out.refused  # "72.3K/100" is a resource cost, not a gem price
    assert inside(dev.taps[0], t.box) and dev.taps[0][1] < 730
    # a real gem price on the same box is still refused
    bad = Target("nav", "furniture_upgrade", t.box, f.id, ("Upgrade", "754"))
    assert gate.tap(bad, reason="test").refused is not None
    assert gate.tap(Target("button", "Finish", t.box, f.id, ("Finish",)), reason="t").refused


def test_target_name_is_allowlisted_nav_only():
    assert "furniture_upgrade" in NAV_TARGETS


# ------------------------------------------------------------------ who may tap it


def test_troop_training_and_tech_research_refuse_it(tmp_path):
    task, ctx, dev, sent = make(tmp_path, [HOUSE])
    t = Target("nav", "furniture_upgrade", (526, 622, 170, 88), 1, ("Upgrade",))
    with pytest.raises(NavigationError):
        TroopTrainingTask(ctx.config)._tap(ctx, t, "test")
    with pytest.raises(NavigationError):
        TechResearchTask(ctx.config)._tap(ctx, t, "test")
    assert dev.taps == []


def test_construction_taps_it_only_inside_its_own_flow(tmp_path):
    task, ctx, dev, sent = make(tmp_path, [HOUSE])
    f = dev.screenshot()
    t = S.parse_furniture_upgrade(f)
    with pytest.raises(NavigationError):
        task._tap(ctx, t, "elsewhere")
    assert dev.taps == []
    task._tap(ctx, t, "furniture", allow_furniture=True)
    assert len(dev.taps) == 1


# ------------------------------------------------------------------ flow (real parsers)

FLOW = ["home", "home_panel_open", HOUSE, HOUSE, "home", "home_panel_open", "home"]


def test_flow_arrow_house_sheet_furniture_tap_back_out_and_recheck_soon(tmp_path):
    task, ctx, dev, sent = make(tmp_path, FLOW)
    result = task.run(ctx)
    assert sent == ["panel_open_tab", "queue_arrow", "furniture_upgrade", "panel_open_tab",
                    "panel_close_tab"], sent
    box = S.parse_furniture_upgrade(fr(HOUSE)).box
    assert inside(dev.taps[2], box) and dev.taps[2][1] < 730
    assert dev.backs == 1  # BACK out of the sheet, never another tap
    # re-check at the furniture's own time (60 s) plus a margin: soon, not a tight loop
    assert ctx.state.furniture_recheck == T0 + timedelta(seconds=90)
    assert result.next_due == T0 + timedelta(seconds=90)
    assert ctx.state.counter("furniture", T0.date()) == 1


def test_recheck_is_cleared_at_the_next_run_and_round_trips(tmp_path):
    cfg = config_from_dict({}, root=tmp_path)
    task = ConstructionTask(cfg)
    st = State()
    st.task("construction").last_run = T0
    st.queue_end["0"] = T0 + timedelta(hours=2)
    st.furniture_recheck = T0 + timedelta(seconds=90)
    assert task.next_due(st, T0) == T0 + timedelta(seconds=90)
    st.save(tmp_path / "s.json")
    assert State.load(tmp_path / "s.json").furniture_recheck == st.furniture_recheck
    assert State.from_dict({}).furniture_recheck is None


def test_no_second_furniture_tap_for_the_same_slot_in_one_run(tmp_path):
    # the panel still shows the slot idle after the tap: the run does not tap the furniture again
    task, ctx, dev, sent = make(tmp_path, FLOW + ["home_panel_open", HOUSE, HOUSE, "home"])
    task.run(ctx)
    assert sent.count("furniture_upgrade") == 1


def test_per_run_cap_blocks_further_furniture_taps(tmp_path):
    task, ctx, dev, sent = make(tmp_path, FLOW)
    task._furniture_taps = 0
    import ksbot.tasks.construction as C
    orig = C.FURNITURE_PER_RUN
    C.FURNITURE_PER_RUN = 0
    try:
        task.run(ctx)
    finally:
        C.FURNITURE_PER_RUN = orig
    assert "furniture_upgrade" not in sent


@pytest.mark.parametrize("cfg,count", [({"max_furniture_per_day": 0}, 0), ({}, 24)])
def test_daily_cap_blocks_furniture_taps(tmp_path, cfg, count):
    st = State()
    if count:
        st.bump("furniture", T0.date(), count)
    task, ctx, dev, sent = make(tmp_path, FLOW, cfg=cfg, state=st)
    task.run(ctx)
    assert "furniture_upgrade" not in sent


def test_config_validation_of_the_daily_cap():
    from ksbot.config import ConfigError
    assert config_from_dict({}).tasks.construction.max_furniture_per_day == 24
    for bad in (-1, "3", True):
        with pytest.raises(ConfigError):
            config_from_dict({"tasks": {"construction": {"max_furniture_per_day": bad}}})


def test_unknown_screen_after_the_tap_backs_out_without_another_tap(tmp_path):
    task, ctx, dev, sent = make(tmp_path, ["home", "home_panel_open", HOUSE, "upgrade_screen",
                                           "upgrade_screen", "upgrade_screen", "home"])
    result = task.run(ctx)
    assert sent.count("furniture_upgrade") == 1
    assert "Upgrade" not in sent  # never a button after a surprise screen
    assert result.status in ("aborted", "skipped", "ok")
