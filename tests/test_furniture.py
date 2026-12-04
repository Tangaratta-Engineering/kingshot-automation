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
from ksbot.navigation import DryRunStop, NavigationError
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
HOUSE = "house_sheet_furniture_native"  # real capture, empty grey bar "0%"
HOUSE20 = "house_sheet_furniture_20pct_native"  # real capture, green partial fill "20%"
HOUSES = (HOUSE, HOUSE20)


def img(name):
    if not isinstance(name, str):
        return name
    im = cv2.imread(str(FIX / f"{name}.png"))
    assert im is not None, name
    return im


def house(pct, text=True):
    """The 20% capture with the header bar repainted for another fill (grey empty part, green
    filled part, optional "N%" text), everything else untouched."""
    im = img(HOUSE20).copy()
    im[520:549, 526:698] = (77, 91, 100)
    im[520:549, 526:526 + int(172 * pct / 100)] = (136, 208, 22)
    if text:
        cv2.putText(im, f"{pct}%", (582, 544), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (255, 255, 255), 2)
    return im


def fr(name, fid=1):
    return Frame(img(name), fid, T0)


def inside(point, box):
    x, y, w, h = box
    return x <= point[0] <= x + w and y <= point[1] <= y + h


def make(tmp_path, names, *, cfg=None, state=None, real_gem=False, live=True):
    config = config_from_dict({"tasks": {"construction": cfg or {}}}, root=tmp_path)
    dev = FakeDevice([img(n) for n in names], advance_on_tap=True)
    gate = TapGate(dev, live=live, stop_file=tmp_path / "STOP", budget=Budget(100, 1000),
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
    real_hold = gate.hold

    def hold(target, seconds, *, reason):
        out = real_hold(target, seconds, reason=reason)
        if out.sent:
            sent.append("hold:" + target.name)
        return out

    gate.hold = hold
    return ConstructionTask(config), ctx, dev, sent


# ------------------------------------------------------------------ parser


@pytest.mark.parametrize("name,pct", [(HOUSE, 0), (HOUSE20, 20)])
def test_real_captures_offer_the_teal_body_upgrade_and_read_the_percent(name, pct):
    f = fr(name)
    t = S.parse_furniture_upgrade(f)
    assert t is not None and t.name == "furniture_upgrade"
    assert S.house_progress(f) == pct
    assert S.parse_building_info(f) is None
    x, y, w, h = t.box
    assert x >= 500 and 600 <= y <= 640 and y + h <= 725


@pytest.mark.parametrize("pct", [0, 1, 20, 50, 99])
@pytest.mark.parametrize("text", [True, False])
def test_any_fill_is_recognised_with_or_without_readable_percent_text(pct, text):
    f = Frame(house(pct, text), 1, T0)
    assert S.parse_furniture_upgrade(f) is not None
    assert S.parse_building_info(f) is None
    if text:
        assert S.house_progress(f) == pct


def test_full_bar_is_not_mistaken_for_a_header_upgrade_button():
    f = Frame(house(100), 1, T0)
    assert S.parse_building_info(f) is None  # the green bar is not a teal header button
    assert S.identify(f) == Screen.UNKNOWN
    assert S.house_progress(f) == 100


def test_teal_header_upgrade_replaces_the_bar_and_the_furniture_target_goes_away():
    f = fr("building_info_sheet")
    assert S.parse_building_info(f).upgrade_button is not None
    assert S.parse_furniture_upgrade(f) is None
    assert S.identify(f) == Screen.BUILDING_INFO


def test_green_fill_gate_accepts_tap_far_from_the_grid(tmp_path):
    dev = FakeDevice([img(HOUSE20)])
    gate = TapGate(dev, live=True, stop_file=tmp_path / "STOP", budget=Budget(100, 1000),
                   gem_check=gem_icon_in_region, shots_dir=tmp_path / "s", rng=random.Random(1))
    t = S.parse_furniture_upgrade(dev.screenshot())
    for _ in range(5):
        out = gate.tap(t, reason="test")
        assert out.refused is None, out.refused  # "977.3K/100" is a resource cost, not a gem price
    assert all(inside(p, t.box) and p[1] < 730 for p in dev.taps)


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
        if p.stem in HOUSES:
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


def test_grey_and_unaffordable_and_red_variants_on_a_partly_filled_bar():
    def grey(im):
        x, y, w, h = S.parse_furniture_upgrade(fr(HOUSE20)).box
        im[y:y + h, x:x + w] = (120, 120, 120)
    base = img(HOUSE20).copy()
    grey(base)
    assert S.parse_furniture_upgrade(Frame(base, 1, T0)) is None
    short = img(HOUSE20).copy()
    x, y, w, h = S.parse_furniture_upgrade(fr(HOUSE20)).box
    short[y + 48:y + h - 6, x + 30:x + w - 6] = short[y + 5, x + 5]
    cv2.putText(short, "50/100", (x + 40, y + 74), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 255), 2)
    assert S.parse_furniture_upgrade(Frame(short, 1, T0)) is None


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



# ------------------------------------------------------------------ the gate's hold

def _gate(tmp_path, names, *, live=True, budget=None, real_gem=True):
    dev = FakeDevice([img(n) for n in names])
    gate = TapGate(dev, live=live, stop_file=tmp_path / "STOP", budget=budget or Budget(100, 1000),
                   gem_check=gem_icon_in_region if real_gem else (lambda i, b: False),
                   shots_dir=tmp_path / "s", rng=random.Random(1))
    return dev, gate


def test_gate_holds_the_furniture_upgrade_inside_its_box(tmp_path):
    dev, gate = _gate(tmp_path, [HOUSE20])
    t = S.parse_furniture_upgrade(dev.screenshot())
    out = gate.hold(t, 5.0, reason="test")
    assert out.refused is None and out.sent
    (x, y, ms), = dev.holds
    assert ms == 5000 and inside((x, y), t.box) and y < 730
    assert dev.taps == []


def test_gate_hold_dry_run_sends_nothing(tmp_path):
    dev, gate = _gate(tmp_path, [HOUSE20], live=False)
    t = S.parse_furniture_upgrade(dev.screenshot())
    out = gate.hold(t, 5.0, reason="test")
    assert out.refused is None and out.simulated and not out.sent
    assert dev.holds == [] and dev.taps == []


@pytest.mark.parametrize("seconds", [0, -1, 8.01, 30])
def test_gate_refuses_holds_outside_the_duration_bounds(tmp_path, seconds):
    dev, gate = _gate(tmp_path, [HOUSE20])
    t = S.parse_furniture_upgrade(dev.screenshot())
    assert gate.hold(t, seconds, reason="test").refused
    assert dev.holds == []
    assert gate.hold(t, 8.0, reason="test").refused is None  # the cap itself is allowed


def test_gate_refuses_holds_on_other_targets(tmp_path):
    dev, gate = _gate(tmp_path, [HOUSE20])
    f = dev.screenshot()
    t = S.parse_furniture_upgrade(f)
    for other in (Target("button", "Upgrade", t.box, f.id, ("Upgrade",)),
                  Target("nav", "queue_arrow", t.box, f.id, ()),
                  Target("nav", "panel_open_tab", t.box, f.id, ()),
                  Target("button", "Finish", t.box, f.id, ("Finish",))):
        assert gate.hold(other, 5.0, reason="test").refused, other.name
    assert dev.holds == []


@pytest.mark.parametrize("name", ["home", "building_info_sheet", "building_info_sheet_hand_mill",
                                  "upgrade_screen", "home_panel_open"])
def test_gate_refuses_holds_on_every_other_screen(tmp_path, name):
    dev, gate = _gate(tmp_path, [name])
    f = dev.screenshot()
    fake = Target("nav", "furniture_upgrade", (526, 622, 170, 88), f.id, ("Upgrade",))
    assert gate.hold(fake, 5.0, reason="test").refused
    assert dev.holds == []


def test_gate_refuses_a_hold_on_a_stale_frame_or_moved_box(tmp_path):
    dev, gate = _gate(tmp_path, [HOUSE20])
    f = dev.screenshot()
    t = S.parse_furniture_upgrade(f)
    stale = Target(t.kind, t.name, t.box, f.id - 1, t.texts)
    assert gate.hold(stale, 5.0, reason="test").refused == "stale frame"
    moved = Target(t.kind, t.name, (t.box[0], t.box[1] + 12, *t.box[2:]), f.id, t.texts)
    assert gate.hold(moved, 5.0, reason="test").refused
    assert dev.holds == []


def test_gate_refuses_holds_on_stop_file_and_budget_and_price(tmp_path):
    dev, gate = _gate(tmp_path, [HOUSE20], budget=Budget(1, 1000))
    f = dev.screenshot()
    t = S.parse_furniture_upgrade(f)
    priced = Target("nav", "furniture_upgrade", t.box, f.id, ("Upgrade", "754"))
    assert gate.hold(priced, 5.0, reason="test").refused
    assert gate.hold(t, 5.0, reason="test").refused is None
    assert "budget" in gate.hold(t, 5.0, reason="test").refused  # one action per cycle: spent
    gate.budget.new_cycle()
    (tmp_path / "STOP").write_text("")
    assert gate.hold(t, 5.0, reason="test").refused == "STOP file present"
    assert len(dev.holds) == 1


def test_adb_hold_is_a_zero_distance_swipe(monkeypatch):
    from ksbot.device import AdbDevice
    calls = []
    d = AdbDevice()
    monkeypatch.setattr(d, "_dev", lambda *a: calls.append(a) or b"")
    d._send_hold(600, 650, 5000)
    assert calls == [("shell", "input", "swipe", "600", "650", "600", "650", "5000")]


def test_only_construction_has_a_hold_path(tmp_path):
    assert hasattr(ConstructionTask, "_hold")
    assert not hasattr(TroopTrainingTask, "_hold") and not hasattr(TechResearchTask, "_hold")
    task, ctx, dev, sent = make(tmp_path, [HOUSE20])
    f = dev.screenshot()
    t = S.parse_furniture_upgrade(f)
    with pytest.raises(NavigationError):
        task._hold(ctx, Target("button", "Upgrade", t.box, f.id, ("Upgrade",)), "x")
    assert dev.holds == []


def test_dry_run_flow_holds_nothing(tmp_path):
    task, ctx, dev, sent = make(tmp_path, [HOUSE20], live=False)
    f = dev.screenshot()
    t = S.parse_furniture_upgrade(f)
    with pytest.raises(DryRunStop):
        task._furniture_upgrade(ctx, 0, f, t)
    assert dev.holds == [] and dev.taps == [] and sent == []


# ------------------------------------------------------------------ flow (real parsers)

HEAD = ["home", "home_panel_open"]
TAIL = ["home", "home_panel_open", "home"]


def test_flow_holds_while_progress_rises_then_backs_out_and_rechecks_soon(tmp_path):
    frames = HEAD + [house(10), house(20), house(30), house(40), "home"] + TAIL
    task, ctx, dev, sent = make(tmp_path, frames, cfg={"max_furniture_holds_per_run": 3})
    result = task.run(ctx)
    assert sent[:2] == ["panel_open_tab", "queue_arrow"]
    assert sent[2:5] == ["hold:furniture_upgrade"] * 3, sent  # run cap 3, no taps
    assert "furniture_upgrade" not in sent  # no fallback tap: every hold raised the %
    box = S.parse_furniture_upgrade(Frame(house(10), 1, T0)).box
    assert all(inside(h[:2], box) and h[1] < 730 and h[2] == 5000 for h in dev.holds)
    assert dev.backs == 1  # the sheet stayed open between holds; one BACK at the end
    assert ctx.state.furniture_recheck == T0 + timedelta(seconds=30)
    assert result.next_due == T0 + timedelta(seconds=30)
    assert ctx.state.counter("furniture", T0.date()) == 3


def test_flow_header_upgrade_appears_and_the_normal_upgrade_path_takes_over(tmp_path):
    frames = HEAD + [house(90), "building_info_sheet", "upgrade_screen", "home", "home_panel_open",
                     "home"]
    task, ctx, dev, sent = make(tmp_path, frames)
    task.run(ctx)
    assert sent[:5] == ["panel_open_tab", "queue_arrow", "hold:furniture_upgrade", "Upgrade",
                        "Upgrade"], sent
    assert dev.backs == 0 and len(dev.holds) == 1
    assert ctx.state.furniture_recheck is None


def test_flow_stalled_progress_stops_after_two_rounds_with_fallback_taps(tmp_path):
    frames = HEAD + [house(10)] * 5 + ["home"] + TAIL
    task, ctx, dev, sent = make(tmp_path, frames)
    result = task.run(ctx)
    assert sent[2:6] == ["hold:furniture_upgrade", "furniture_upgrade"] * 2, sent
    assert len(dev.holds) == 2 and dev.backs == 1
    assert ctx.state.furniture_recheck is None  # no progress: the normal schedule
    assert result.next_due != T0 + timedelta(seconds=30)


def test_flow_a_fallback_tap_that_raises_the_percent_continues(tmp_path):
    frames = HEAD + [house(10), house(10), house(20), house(20), house(20), house(20), house(20),
                     "home"] + TAIL
    task, ctx, dev, sent = make(tmp_path, frames)
    task.run(ctx)
    # hold(no rise) tap(rise) hold(no) tap(no) hold(no) tap(no) -> two stalls in a row -> stop
    assert sent[2:8] == ["hold:furniture_upgrade", "furniture_upgrade"] * 3, sent
    assert ctx.state.furniture_recheck == T0 + timedelta(seconds=30)  # progress was made


def test_flow_per_run_cap_counts_holds_and_fallback_taps(tmp_path):
    frames = HEAD + [house(10)] * 8 + ["home"] + TAIL
    task, ctx, dev, sent = make(tmp_path, frames, cfg={"max_furniture_holds_per_run": 1})
    task.run(ctx)
    assert len(dev.holds) == 1 and "furniture_upgrade" not in sent  # no budget left for a tap


def test_flow_zero_run_cap_does_nothing(tmp_path):
    task, ctx, dev, sent = make(tmp_path, HEAD + [house(10), "home"] + TAIL,
                                cfg={"max_furniture_holds_per_run": 0})
    task.run(ctx)
    assert dev.holds == [] and "furniture_upgrade" not in sent


def test_flow_daily_cap_counts_each_action(tmp_path):
    st = State()
    st.bump("furniture", T0.date(), 98)
    frames = HEAD + [house(10), house(20), house(30), house(40), "home"] + TAIL
    task, ctx, dev, sent = make(tmp_path, frames, state=st, cfg={"max_furniture_holds_per_run": 10})
    task.run(ctx)
    assert len(dev.holds) == 2 and ctx.state.counter("furniture", T0.date()) == 100


@pytest.mark.parametrize("cfg,count", [({"max_furniture_per_day": 0}, 0), ({}, 100)])
def test_flow_daily_cap_blocks_everything(tmp_path, cfg, count):
    st = State()
    if count:
        st.bump("furniture", T0.date(), count)
    task, ctx, dev, sent = make(tmp_path, HEAD + [house(10), "home"] + TAIL, cfg=cfg, state=st)
    task.run(ctx)
    assert dev.holds == [] and "furniture_upgrade" not in sent


def test_flow_sheet_vanishes_after_a_hold_stops_without_another_action(tmp_path):
    task, ctx, dev, sent = make(tmp_path, HEAD + [house(10), "home", "home_panel_open", "home"])
    task.run(ctx)
    assert len(dev.holds) == 1 and "furniture_upgrade" not in sent
    assert ctx.state.furniture_recheck is None


def test_flow_unknown_or_risky_screen_after_a_hold_stops(tmp_path):
    task, ctx, dev, sent = make(tmp_path, HEAD + [house(10), "upgrade_screen", "upgrade_screen",
                                                    "home", "home_panel_open", "home"])
    task.run(ctx)
    assert len(dev.holds) == 1 and "furniture_upgrade" not in sent
    assert sent.count("Upgrade") == 0  # never a button after a surprise screen


def test_flow_button_no_longer_offered_stops(tmp_path):
    g = house(20)
    x, y, w, h = S.parse_furniture_upgrade(Frame(g, 1, T0)).box
    g[y:y + h, x:x + w] = (120, 120, 120)  # the button went grey
    task, ctx, dev, sent = make(tmp_path, HEAD + [house(10), g, "home", "home_panel_open", "home"])
    task.run(ctx)
    assert len(dev.holds) == 1 and "furniture_upgrade" not in sent and dev.backs == 1


def test_recheck_is_cleared_at_the_next_run_and_round_trips(tmp_path):
    cfg = config_from_dict({}, root=tmp_path)
    task = ConstructionTask(cfg)
    st = State()
    st.task("construction").last_run = T0
    st.queue_end["0"] = T0 + timedelta(hours=2)
    st.furniture_recheck = T0 + timedelta(seconds=30)
    assert task.next_due(st, T0) == T0 + timedelta(seconds=30)
    st.save(tmp_path / "s.json")
    assert State.load(tmp_path / "s.json").furniture_recheck == st.furniture_recheck
    assert State.from_dict({}).furniture_recheck is None


def test_config_validation_of_the_caps():
    from ksbot.config import ConfigError
    c = config_from_dict({}).tasks.construction
    assert c.max_furniture_per_day == 100 and c.max_furniture_holds_per_run == 6
    for key in ("max_furniture_per_day", "max_furniture_holds_per_run"):
        for bad in (-1, "3", True):
            with pytest.raises(ConfigError):
                config_from_dict({"tasks": {"construction": {key: bad}}})
        assert getattr(config_from_dict({"tasks": {"construction": {key: 0}}}).tasks.construction,
                       key) == 0
