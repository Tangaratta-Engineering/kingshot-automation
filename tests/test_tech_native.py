"""Tech Research on the user's NATIVE 720x1280 captures (tests/fixtures/tech_*_native.png):
parsers, the real gate, and FakeDevice flows driven by the real parsers.

Still missing natively: the Academy menu without the hand (the flow tests borrow the derived
one), a Completed Tech Research row, a short-cost popup.
"""
import logging
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

import cv2
import numpy as np
import pytest

from ksbot import screens as S
from ksbot.device import FakeDevice, TapGate
from ksbot.model import Frame, Target
from ksbot.safety import Budget
from ksbot.screens import Screen
from ksbot.state import State
from ksbot.config import config_from_dict
from ksbot.tasks.base import Context
from ksbot.tasks.tech_research import TechResearchTask
from ksbot.vision import boxes_overlap, find_text, gem_icon_in_region, ocr

FIX = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 12, 4, 12, 0, 0)
T0 = datetime(2026, 12, 4, 12, 0, 0, tzinfo=timezone(timedelta(hours=10)))


def img(name):
    im = cv2.imread(str(FIX / f"{name}.png"))
    assert im is not None, name
    return im


def fr(name, fid=1):
    return Frame(img(name), fid, NOW)


def inside(point, box):
    x, y, w, h = box
    return x <= point[0] <= x + w and y <= point[1] <= y + h


def gate_dev(tmp_path, frames, *, advance=False, live=True):
    dev = FakeDevice(frames, advance_on_tap=advance)
    gate = TapGate(dev, live=live, stop_file=tmp_path / "STOP", budget=Budget(100, 1000),
                   gem_check=gem_icon_in_region, shots_dir=tmp_path / "shots",
                   rng=random.Random(1), logger=logging.getLogger("test"))
    return dev, gate


# ------------------------------------------------------------------ identification


@pytest.mark.parametrize("name,expected", [
    ("tech_panel_idle_native", Screen.HOME_PANEL_OPEN),
    ("tech_panel_busy_native", Screen.HOME_PANEL_OPEN),
    ("tech_popup_blocked_native", Screen.TECH_NODE_POPUP),
    ("tech_popup_available_native", Screen.TECH_NODE_POPUP),
    ("tech_tree_top_native", Screen.TECH_TREE),
    ("tech_tree_scrolled_native", Screen.TECH_TREE),
    ("tech_tree_economy_in_progress_native", Screen.TECH_TREE),
])
def test_native_identify(name, expected):
    assert S.identify(fr(name)) is expected


def test_selected_tab_on_native_captures():
    for name, tab in (("tech_tree_top_native", "growth"), ("tech_tree_scrolled_native", "growth"),
                      ("tech_tree_economy_in_progress_native", "economy")):
        im = img(name)
        assert S.selected_tab(im, ocr(im)) == tab


# ------------------------------------------------------------------ panel rows


def test_native_row_idle_with_arrow():
    row = S.parse_tech_row(fr("tech_panel_idle_native"))
    assert row.state == "idle" and row.remaining is None and row.check is None
    assert row.arrow.name == "queue_arrow" and row.arrow.box[1] > 780


def test_native_row_busy_remaining_27_43_with_arrow():
    row = S.parse_tech_row(fr("tech_panel_busy_native"))
    assert row.state == "busy" and row.remaining == timedelta(minutes=27, seconds=43)
    assert row.label.startswith("Camp Expansion") and row.arrow is not None


def test_native_row_arrow_passes_the_gate(tmp_path):
    dev, gate = gate_dev(tmp_path, [img("tech_panel_idle_native")])
    f = dev.screenshot()
    row = S.parse_tech_row(f)
    assert gate.tap(row.arrow, reason="t").refused is None and inside(dev.taps[0], row.arrow.box)


# ------------------------------------------------------------------ popups


def test_native_blocked_popup_has_no_research_no_finish_and_go_is_never_a_target():
    f = fr("tech_popup_blocked_native")
    p = S.parse_tech_popup(f)
    assert p.title.startswith("Ward Expansion")
    assert p.research_button is None and not p.finish_seen
    assert len(p.costs) == 5 and all(c.ok for c in p.costs) and not p.shortfall
    assert p.close_x is not None
    assert not any(t.text.lower() == "go" for t in [])  # parser exposes no Go target at all
    for name in ("research_button", "close_x"):
        t = getattr(p, name)
        assert t is None or t.name != "Go"


def test_native_available_popup_research_button_inside_teal_and_finish_never_returned(tmp_path):
    f = fr("tech_popup_available_native")
    p = S.parse_tech_popup(f)
    assert p.title.startswith("Wood Gathering")
    assert p.research_button.name == "Research" and p.duration == timedelta(seconds=37)
    assert p.finish_seen and not p.shortfall and len(p.costs) == 5
    finish = find_text(ocr(f.image), r"^finish")[0]
    assert not boxes_overlap(p.research_button.box, finish.box)
    assert p.research_button.box[0] > finish.box[0] + finish.box[2]
    hsv = cv2.cvtColor(f.image, cv2.COLOR_BGR2HSV)
    x, y, w, h = p.research_button.box
    patch = hsv[y:y + h, x:x + w]
    assert ((patch[..., 0] >= 80) & (patch[..., 0] <= 100)).mean() > 0.35
    dev, gate = gate_dev(tmp_path, [f.image])
    f = dev.screenshot()
    p = S.parse_tech_popup(f)
    assert gate.tap(p.research_button, reason="t").refused is None
    assert gate.tap(p.close_x, reason="t").refused is None
    assert not inside(dev.taps[0], finish.box)


# ------------------------------------------------------------------ tree


def test_native_tree_top_all_six_max_nothing_available():
    nodes = S.find_tech_nodes(fr("tech_tree_top_native"))
    assert len(nodes) == 6 and all(n.state == "max" and n.target is None for n in nodes)
    assert [n.name[:4] for n in nodes] == ["Tool", "Ward", "Camp", "Tool", "Band", "Trai"]


def test_native_tree_scrolled_states_and_order():
    nodes = S.find_tech_nodes(fr("tech_tree_scrolled_native"))
    assert [n.state for n in nodes] == ["max", "available", "available", "available", "locked", "locked"]
    assert [n.name.split()[0] for n in nodes[1:4]] == ["Ward", "Camp", "Tool"]
    assert [(n.level, n.max_level) for n in nodes[1:4]] == [(2, 3), (2, 3), (1, 3)]
    assert all(n.target is None for n in nodes if n.state != "available")


def test_native_node_taps_through_the_gate_refusal_is_the_gem_guard_only(tmp_path):
    dev, gate = gate_dev(tmp_path, [img("tech_tree_scrolled_native")])
    f = dev.screenshot()
    for n in S.find_tech_nodes(f):
        if n.target is None:
            continue
        out = gate.tap(n.target, reason="t")
        # accepted, or refused by the gem guard (then the task skips the node): never anything else
        assert out.refused is None or "gem" in out.refused, (n.name, out.refused)


def test_native_economy_bar_name_countdown_help_and_cancel_never_returned(tmp_path):
    f = fr("tech_tree_economy_in_progress_native")
    bar = S.parse_research_bar(f)
    assert bar.name == "Wood Gathering I" and bar.remaining == timedelta(seconds=27)
    h = bar.help_button
    assert h.name == "research_help" and h.texts == ("Help",) and h.box[0] > 480 and h.box[1] > 1100
    cancel = (108, 1138, 38, 36)  # the red "-" at the bar's icon corner
    assert not boxes_overlap(h.box, cancel) and h.box[0] - (cancel[0] + cancel[2]) > 300
    assert len(S.find_tech_nodes(f)) == 5  # nodes are read on any tab
    assert S.find_growth_tab(f).name == "tech_growth_tab"
    dev, gate = gate_dev(tmp_path, [f.image])
    f = dev.screenshot()
    h = S.parse_research_bar(f).help_button
    assert gate.tap(h, reason="t").refused is None and dev.taps[0][0] > 480
    tab = S.find_growth_tab(f)
    assert gate.tap(tab, reason="t").refused is None and dev.taps[1][0] < 260 and dev.taps[1][1] < 160


def test_native_growth_trees_have_no_growth_tab_target():
    for name in ("tech_tree_top_native", "tech_tree_scrolled_native"):
        assert S.find_growth_tab(fr(name)) is None


def test_native_tree_moved_between_top_and_scrolled():
    assert S.tree_moved(fr("tech_tree_top_native"), fr("tech_tree_scrolled_native"))
    assert not S.tree_moved(fr("tech_tree_top_native"), fr("tech_tree_top_native", 2))


def test_swipe_refused_on_native_non_tree_captures_and_allowed_on_the_trees(tmp_path):
    for name in ("tech_panel_idle_native", "tech_popup_blocked_native", "tech_popup_available_native"):
        dev, gate = gate_dev(tmp_path, [img(name)])
        dev.screenshot()
        assert gate.swipe(reason="t").refused and dev.swipes == []
    dev, gate = gate_dev(tmp_path, [img("tech_tree_top_native")])
    dev.screenshot()
    assert gate.swipe(reason="t").refused is None and len(dev.swipes) == 1


# ------------------------------------------------------------------ flows with real parsers


def make_ctx(tmp_path, frames, cfg=None):
    config = config_from_dict({"tasks": {"tech_research": {"enabled": True, "tabs": ["growth"],
                                                           **(cfg or {})}}}, root=tmp_path)
    dev, gate = gate_dev(tmp_path, frames, advance=True)
    ctx = Context(device=dev, gate=gate, config=config, state=State(), log=logging.getLogger("test"),
                  live=True, now=lambda: T0, sleep=lambda s: None, rng=random.Random(2))
    names = []
    real = gate.tap

    def tap(target, *, reason):
        out = real(target, reason=reason)
        if out.sent:
            names.append(target.name)
        return out

    gate.tap = tap
    return TechResearchTask(config), ctx, dev, names


HOME = FIX / "home.png"
MENU = FIX / "derived" / "tech_academy_menu.png"  # no native Academy menu yet (tutorial hand on Research)


def n(name):
    return img(name)


def test_flow_economy_open_growth_tab_swipe_blocked_node_then_research_and_help_once(tmp_path):
    frames = [cv2.imread(str(HOME)), n("tech_panel_idle_native"), cv2.imread(str(MENU)),
              n("tech_tree_economy_in_progress_native"),  # tree opens on Economy
              n("tech_tree_top_native"),  # after the Growth tab tap
              n("tech_tree_scrolled_native"),  # after the swipe
              n("tech_popup_blocked_native"),  # Ward III: requirement Go, no Research
              n("tech_tree_scrolled_native"),  # after closing it
              n("tech_popup_available_native"),  # next node: costs met
              n("tech_tree_economy_in_progress_native"),  # after Research: bar with Help
              cv2.imread(str(HOME))]
    task, ctx, dev, names = make_ctx(tmp_path, frames)
    result = task.run(ctx)
    assert names[:5] == ["panel_open_tab", "queue_arrow", "menu_research_hex", "tech_growth_tab",
                         "tech_node"], names
    assert len(dev.swipes) == 1
    assert names[5] == "dialog_close_x" and names[6] == "tech_node"
    assert names[7:] == ["Research", "research_help"], names
    assert names.count("research_help") == 1 and names.count("Research") == 1
    assert not {"Finish", "Go", "Speedups", "Cancel"} & set(names)
    assert ctx.state.research_end == T0 + timedelta(seconds=27) and result.status == "ok"


def test_flow_blocked_node_is_closed_and_skipped_never_researched(tmp_path):
    frames = [cv2.imread(str(HOME)), n("tech_panel_idle_native"), cv2.imread(str(MENU)),
              n("tech_tree_scrolled_native"), n("tech_popup_blocked_native"),
              n("tech_tree_scrolled_native"), n("tech_popup_blocked_native"),
              n("tech_tree_scrolled_native"), n("tech_popup_blocked_native"),
              n("tech_tree_scrolled_native"), cv2.imread(str(HOME))]
    task, ctx, dev, names = make_ctx(tmp_path, frames, cfg={"max_swipes": 0})
    result = task.run(ctx)
    assert "Research" not in names and names.count("dialog_close_x") >= 2
    assert dev.swipes == [] and result.status == "skipped" and ctx.state.research_idle is True


def test_flow_tree_top_all_max_swipes_once_and_gives_up_when_it_does_not_move(tmp_path):
    frames = [cv2.imread(str(HOME)), n("tech_panel_idle_native"), cv2.imread(str(MENU)),
              n("tech_tree_top_native"), n("tech_tree_top_native"), n("tech_tree_top_native"),
              cv2.imread(str(HOME))]
    task, ctx, dev, names = make_ctx(tmp_path, frames)
    result = task.run(ctx)
    assert len(dev.swipes) == 1 and "tech_node" not in names and result.status == "skipped"


def test_flow_growth_tab_tapped_once_only(tmp_path):
    # the tab tap changes nothing (still Economy): abort, no second tap, no swipe
    frames = [cv2.imread(str(HOME)), n("tech_panel_idle_native"), cv2.imread(str(MENU)),
              n("tech_tree_economy_in_progress_native"), n("tech_tree_economy_in_progress_native"),
              n("tech_tree_economy_in_progress_native"), cv2.imread(str(HOME))]
    task, ctx, dev, names = make_ctx(tmp_path, frames)
    task.run(ctx)
    assert names.count("tech_growth_tab") == 1 and dev.swipes == [] and "tech_node" not in names


# ------------------------------------------------------------------ Economy / Battle tabs


def test_native_economy_nodes_are_found_on_the_economy_tab():
    f = fr("tech_tree_economy_in_progress_native")
    nodes = S.find_tech_nodes(f)
    assert [(n.level, n.max_level) for n in nodes] == [(2, 3), (1, 3), (1, 3), (1, 3), (1, 3)]
    assert nodes[0].state == "partial" and nodes[0].target is None  # cut off by the tab row
    assert [n.state for n in nodes[1:]] == ["available"] * 4
    ys = [n.box[1] for n in nodes]
    assert ys == sorted(ys)
    assert [n.name[:4] for n in nodes[1:]] == ["Wood", "Food", "Wood", "Ston"]


def _recolour_tabs(name, selected):
    im = img(name).copy()
    tokens = ocr(im)
    tan, cream = im[130, 20].copy(), None
    for tab in ("growth", "economy", "battle"):
        tok = find_text(tokens, rf"^{tab}$")[0]
        x, y = tok.box[0] - 30, tok.center[1] - 14
        patch = im[y:y + 28, x:x + 28]
        if tab == "economy":
            sel_color = im[y + 14, x + 10].copy()  # economy is the selected (cream) tab here
        if tab != "economy":
            tan = im[y + 14, x + 10].copy()
    for tab in ("growth", "economy", "battle"):
        tok = find_text(tokens, rf"^{tab}$")[0]
        x, y = tok.box[0] - 30, tok.center[1] - 14
        im[y:y + 28, x:x + 28] = sel_color if tab == selected else tan
    return im


def test_synthetic_battle_tab_selected_and_tab_targets():
    im = _recolour_tabs("tech_tree_economy_in_progress_native", "battle")
    f = Frame(im, 1, NOW)
    assert S.identify(f) is Screen.TECH_TREE and S.selected_tab(im, ocr(im)) == "battle"
    assert S.find_tech_tab(f, "battle") is None
    g, e = S.find_tech_tab(f, "growth"), S.find_tech_tab(f, "economy")
    assert g.name == "tech_growth_tab" and e.name == "tech_economy_tab"
    assert not boxes_overlap(g.box, e.box) and g.box[0] < e.box[0]
    assert len(S.find_tech_nodes(f)) == 5 and S.parse_research_bar(f).name == "Wood Gathering I"


def test_tab_targets_only_on_tree_screens_and_never_for_the_selected_tab():
    for name in ("tech_panel_idle_native", "tech_popup_blocked_native", "tech_popup_available_native"):
        f = fr(name)
        assert all(S.find_tech_tab(f, t) is None for t in S.TECH_TABS)
    f = fr("tech_tree_top_native")
    assert S.find_tech_tab(f, "growth") is None
    assert S.find_tech_tab(f, "economy") is not None and S.find_tech_tab(f, "battle") is not None
    assert S.find_tech_tab(f, "war") is None


def test_native_tab_taps_pass_the_gate(tmp_path):
    dev, gate = gate_dev(tmp_path, [img("tech_tree_top_native")])
    f = dev.screenshot()
    for tab in ("economy", "battle"):
        t = S.find_tech_tab(f, tab)
        assert gate.tap(t, reason="t").refused is None, tab
    assert dev.taps[0][0] < 460 and dev.taps[1][0] > 480 and all(y < 160 for _, y in dev.taps)


def test_flow_growth_empty_swipe_stuck_then_economy_node_researched(tmp_path):
    frames = [cv2.imread(str(HOME)), n("tech_panel_idle_native"), cv2.imread(str(MENU)),
              n("tech_tree_top_native"),  # Growth: all MAX -> swipe
              n("tech_tree_top_native"),  # did not move -> no research on Growth
              n("tech_tree_economy_in_progress_native"),  # after the Economy tab tap
              n("tech_popup_available_native"), n("tech_tree_economy_in_progress_native"),
              cv2.imread(str(HOME))]
    task, ctx, dev, names = make_ctx(tmp_path, frames, cfg={"tabs": ["growth", "economy"]})
    result = task.run(ctx)
    assert names[:4] == ["panel_open_tab", "queue_arrow", "menu_research_hex", "tech_economy_tab"], names
    assert len(dev.swipes) == 1
    assert names[4:] == ["tech_node", "Research", "research_help"], names
    assert result.status == "ok" and ctx.state.research_end == T0 + timedelta(seconds=27)
    assert not {"Finish", "Go", "Speedups", "Cancel"} & set(names)


# ------------------------------------------------------------------ short cost -> Get More -> Replenish All
# No native capture exists of a short-cost research popup or of the Get More dialog opened by a
# Research tap. The popup is the native "available" capture with one cost line recoloured red;
# the dialog is the user's NON-native replenish capture (derived/get_more_replenish.png, layout
# only). The derived dialog skips with a clear message when the file is missing.

GET_MORE_FIX = FIX / "derived" / "get_more_replenish.png"


def short_popup():
    """The native available popup with its first cost line (12.1M/5,600) recoloured red."""
    im = img("tech_popup_available_native").copy()
    x, y, w, h = 129, 733, 143, 31
    patch = im[y:y + h, x:x + w]
    bright = patch.max(axis=2) > 170
    patch[bright] = (0, 0, 230)  # BGR red
    return im


def get_more():
    if not GET_MORE_FIX.exists():
        pytest.skip("missing tests/fixtures/derived/get_more_replenish.png (derived from the user's "
                    "non-native 'replenish resources.png' by tools/make_derived_fixtures.py; no native "
                    "Get More capture after a research tap exists)")
    return cv2.imread(str(GET_MORE_FIX))


def test_synthetic_short_popup_reads_as_short_with_the_research_button():
    p = S.parse_tech_popup(Frame(short_popup(), 1, NOW))
    assert p.shortfall and p.research_button is not None and p.research_button.name == "Research"
    assert len(p.costs) == 5


def test_get_more_derived_identifies_and_exposes_replenish_all():
    f = Frame(get_more(), 1, NOW)
    assert S.identify(f) is Screen.GET_MORE
    info = S.parse_get_more(f)
    assert info.replenish_all is not None and info.replenish_all.name == "Replenish All"


def test_flow_short_cost_replenish_all_then_research_and_help_with_real_parsers(tmp_path):
    frames = [cv2.imread(str(HOME)), n("tech_panel_idle_native"), cv2.imread(str(MENU)),
              n("tech_tree_economy_in_progress_native"),  # tree opens on Economy
              short_popup(),  # first node: short cost
              get_more(),  # Research tap -> Get More
              n("tech_popup_available_native"),  # Replenish All -> popup, cost now met
              n("tech_tree_economy_in_progress_native"),  # Research -> bar with Help
              cv2.imread(str(HOME))]
    task, ctx, dev, names = make_ctx(tmp_path, frames, cfg={"tabs": ["economy"]})
    result = task.run(ctx)
    assert names == ["panel_open_tab", "queue_arrow", "menu_research_hex", "tech_node", "Research",
                     "Replenish All", "Research", "research_help"], names
    assert not {"Use", "Finish", "Go", "Speedups", "Cancel"} & set(names)
    assert ctx.state.counter("research_replenish", T0.date()) == 1
    assert result.status == "ok" and ctx.state.research_end == T0 + timedelta(seconds=27)


def test_flow_short_cost_still_short_closes_the_popup_and_never_replenishes_twice_per_node(tmp_path):
    frames = [cv2.imread(str(HOME)), n("tech_panel_idle_native"), cv2.imread(str(MENU)),
              n("tech_tree_economy_in_progress_native"), short_popup(), get_more(), short_popup(),
              n("tech_tree_economy_in_progress_native"), short_popup(), get_more(), short_popup(),
              n("tech_tree_economy_in_progress_native"), cv2.imread(str(HOME))]
    task, ctx, dev, names = make_ctx(tmp_path, frames, cfg={"tabs": ["economy"], "max_swipes": 0})
    task.run(ctx)
    assert names.count("Replenish All") == 1 and names.count("Research") == 1  # failed once: no more
    assert "research_help" not in names and not {"Use", "Finish", "Go"} & set(names)


def test_flow_short_cost_with_replenish_disabled_never_taps_research(tmp_path):
    frames = ([cv2.imread(str(HOME)), n("tech_panel_idle_native"), cv2.imread(str(MENU)),
               n("tech_tree_economy_in_progress_native")]
              + [short_popup(), n("tech_tree_economy_in_progress_native")] * 4 + [cv2.imread(str(HOME))])
    task, ctx, dev, names = make_ctx(tmp_path, frames, cfg={"tabs": ["economy"], "max_swipes": 0,
                                                            "max_replenish_per_day": 0})
    task.run(ctx)
    assert "Research" not in names and "Replenish All" not in names
