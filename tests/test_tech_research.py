"""Tech research task flows on FakeDevice with a mark-per-frame stand-in for the screens API
(the real parsers are covered by tests/test_tech_screens.py), plus config / state / registry
round trips and the troop / construction refusal tests."""
import logging
import random
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from ksbot import screens
from ksbot.config import ConfigError, config_from_dict, load_config
from ksbot.device import FakeDevice, TapGate
from ksbot.model import Target
from ksbot.navigation import NavigationError
from ksbot.safety import Budget
from ksbot.screens import GetMoreInfo, ResearchBar, Screen, TechNode, TechPopup, TechRow
from ksbot.state import State
from ksbot.tasks import build_tasks
from ksbot.tasks.base import Context
from ksbot.tasks.tech_research import TechResearchTask

T0 = datetime(2026, 12, 4, 12, 0, 0, tzinfo=timezone(timedelta(hours=10)))
FALLBACK = timedelta(minutes=30)
DURATION = timedelta(minutes=24, seconds=23)
BAR_LEFT = timedelta(minutes=24, seconds=20)


def blank(mark=0):
    img = np.zeros((1280, 720, 3), np.uint8)
    img[0, 0, 0] = mark
    return img


def mark(frame):
    return int(frame.image[0, 0, 0])


def nav(frame, name, box):
    return Target("nav", name, box, frame.id)


def inside(point, box):
    x, y, w, h = box
    return x <= point[0] <= x + w and y <= point[1] <= y + h


HOME, PANEL_IDLE, PANEL_BUSY, PANEL_DONE, PANEL_UNKNOWN = 10, 20, 21, 22, 23
MENU, UNKNOWN, GET_MORE = 30, 50, 60
# tree marks 40..49 -> node lists; popup marks 70..79
TREES = {
    40: [("Bandaging", None, "max"), ("Camp", (1, 3), "locked"), ("Ward", (2, 3), "available"),
         ("Tool", (0, 3), "available")],
    41: [("Bandaging", None, "max"), ("Tooling", None, "max")],  # nothing available
    42: [("Bandaging", None, "max"), ("Ward", (2, 3), "available")],  # after a swipe
    43: [("Bandaging", None, "max")],
    44: [("Bandaging", None, "max")],
    45: [("Bandaging", None, "max")],
    46: [("Ward", (2, 3), "available")],  # the same tree once research runs (bar visible)
    100: [("Wood Output", (1, 3), "available"), ("Bread", (2, 3), "available")],  # Economy tab
    101: [("Bread", None, "max")], 102: [("Bread", None, "max")], 103: [("Bread", None, "max")],
    110: [("Bulwark", (0, 3), "available")],  # Battle tab
    111: [("Bulwark", None, "max")], 112: [("Bulwark", None, "max")], 113: [("Bulwark", None, "max")],
}


def tab_of(m):
    return "economy" if 100 <= m < 110 else "battle" if 110 <= m < 120 else "growth"

POPUP_OK, POPUP_SHORT, POPUP_NOBUTTON, POPUP_NOCOST = 70, 71, 72, 73
SCREEN_NAME = {HOME: "HOME", MENU: "BUILDING_MENU", UNKNOWN: "UNKNOWN", GET_MORE: "GET_MORE",
               PANEL_IDLE: "HOME_PANEL_OPEN", PANEL_BUSY: "HOME_PANEL_OPEN",
               PANEL_DONE: "HOME_PANEL_OPEN", PANEL_UNKNOWN: "HOME_PANEL_OPEN",
               **{m: "TECH_TREE" for m in TREES},
               **{m: "TECH_NODE_POPUP" for m in (POPUP_OK, POPUP_SHORT, POPUP_NOBUTTON, POPUP_NOCOST)}}
BOX_ARROW = (382, 803, 46, 50)
BOX_CHECK = (380, 800, 50, 50)
BOX_HEX = (449, 692, 72, 72)
BOX_RESEARCH = (373, 944, 272, 82)
BOX_HELP = (526, 1161, 162, 70)
BOX_X = (620, 242, 36, 36)
BOX_REPLENISH = (200, 1000, 300, 80)
BOX_BUILDING = (280, 510, 120, 110)
NODE_BOXES = [(100 + 140 * i, 300 + 60 * i, 64, 64) for i in range(6)]


def install(monkeypatch, *, bar=True, bubble=False, popups=None, panels=None, close_x=True,
            get_more_ok=True, replenish_btn=True):
    monkeypatch.setattr(screens, "identify", lambda f: getattr(Screen, SCREEN_NAME[mark(f)]))
    monkeypatch.setattr(screens, "tree_moved", lambda a, b: mark(a) != mark(b))
    monkeypatch.setattr(screens, "ocr", lambda image, region=None: [])
    monkeypatch.setattr(screens, "selected_tab", lambda image, tokens: tab_of(int(image[0, 0, 0])))
    monkeypatch.setattr(screens, "find_tech_tab", lambda f, tab: nav(f, f"tech_{tab}_tab", (60, 90, 160, 55))
                        if tab_of(mark(f)) != tab and SCREEN_NAME[mark(f)] == "TECH_TREE" else None)
    panel = {PANEL_IDLE: "idle", PANEL_BUSY: "busy", PANEL_DONE: "completed", PANEL_UNKNOWN: "unknown",
             **(panels or {})}

    def row(f):
        st = panel[mark(f)]
        return TechRow(st, "Tech Research", BAR_LEFT if st == "busy" else None,
                       None if st == "completed" else nav(f, "queue_arrow", BOX_ARROW),
                       nav(f, "queue_check", BOX_CHECK) if st == "completed" else None)

    def nodes(f):
        out = []
        for i, (name, lv, state) in enumerate(TREES[mark(f)]):
            tgt = nav(f, "tech_node", NODE_BOXES[i]) if state == "available" else None
            out.append(TechNode(name, lv[0] if lv else None, lv[1] if lv else None, state,
                                NODE_BOXES[i], tgt))
        return out

    table = {POPUP_OK: dict(shortfall=False, button=True, costs=5),
             POPUP_SHORT: dict(shortfall=True, button=True, costs=5),
             POPUP_NOBUTTON: dict(shortfall=False, button=False, costs=5),
             POPUP_NOCOST: dict(shortfall=False, button=True, costs=0), **(popups or {})}

    def popup(f):
        c = table[mark(f)]
        button = Target("button", "Research", BOX_RESEARCH, f.id, ("Research", "00:24:23")) \
            if c["button"] else None
        return TechPopup("Tool Enhancement III", [object()] * c["costs"], c["shortfall"], button,
                         DURATION, True, nav(f, "dialog_close_x", BOX_X) if close_x else None)

    def get_more(f):
        if not get_more_ok:
            return None
        return GetMoreInfo("Iron", 5, 110, [], Target("button", "Replenish All", BOX_REPLENISH, f.id,
                                                      ("Replenish All",)) if replenish_btn else None,
                           nav(f, "dialog_close_x", BOX_X) if close_x else None)

    monkeypatch.setattr(screens, "parse_get_more", get_more)
    monkeypatch.setattr(screens, "parse_tech_row", row)
    monkeypatch.setattr(screens, "find_tech_nodes", nodes)
    monkeypatch.setattr(screens, "parse_tech_popup", popup)
    monkeypatch.setattr(screens, "parse_research_bar", lambda f: ResearchBar(
        "Tool Enhancement III", BAR_LEFT, nav(f, "research_help", BOX_HELP)) if bar else None)
    monkeypatch.setattr(screens, "parse_research_hex", lambda f: Target(
        "nav", "menu_research_hex", BOX_HEX, f.id, ("Research",)))
    monkeypatch.setattr(screens, "parse_building_at_camera", lambda f, after_tap=False: nav(
        f, "building_at_camera", BOX_BUILDING) if bubble and after_tap and mark(f) == HOME else None)
    monkeypatch.setattr(screens, "parse_building_queue", lambda f: [object()])
    monkeypatch.setattr(screens, "find_panel_open_tab", lambda f: nav(f, "panel_open_tab", (0, 500, 32, 100)))
    monkeypatch.setattr(screens, "find_panel_close_tab", lambda f: nav(f, "panel_close_tab", (449, 500, 32, 100)))
    monkeypatch.setattr(screens, "find_town_tab", lambda f: nav(f, "panel_town_tab", (16, 244, 130, 50)))
    monkeypatch.setattr(screens, "find_dialog_close_x", lambda f: nav(f, "dialog_close_x", BOX_X))
    monkeypatch.setattr(screens, "find_back_arrow", lambda f: nav(f, "back_arrow", (10, 10, 60, 60)))


def make(tmp_path, marks, *, live=True, cfg=None, state=None, budget=None):
    config = config_from_dict({"tasks": {"tech_research": {"enabled": True, "tabs": ["growth"],
                                                           **(cfg or {})}}},
                              root=tmp_path)
    dev = FakeDevice([blank(m) for m in marks], advance_on_tap=True)
    gate = TapGate(dev, live=live, stop_file=tmp_path / "STOP", budget=budget or Budget(100, 1000),
                   gem_check=lambda img, box: False, shots_dir=tmp_path / "shots",
                   rng=random.Random(1))
    ctx = Context(device=dev, gate=gate, config=config, state=state or State(),
                  log=logging.getLogger("test"), live=live, now=lambda: T0, sleep=lambda s: None,
                  rng=random.Random(2))
    names = []
    real_tap = gate.tap

    def tap(target, *, reason):
        out = real_tap(target, reason=reason)
        if out.sent:
            names.append(target.name)
        return out

    gate.tap = tap
    return TechResearchTask(config), ctx, dev, names


# ------------------------------------------------------------------ start a research


def test_idle_row_to_started_research_taps_the_expected_chain_and_records_the_end(tmp_path, monkeypatch):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, [HOME, PANEL_IDLE, MENU, 40, 70, 46, HOME])
    result = task.run(ctx)
    assert names == ["panel_open_tab", "queue_arrow", "menu_research_hex", "tech_node", "Research",
                     "research_help"]
    assert inside(dev.taps[3], NODE_BOXES[2])  # the first AVAILABLE node (Ward), not Bandaging/Camp
    assert inside(dev.taps[4], BOX_RESEARCH) and inside(dev.taps[5], BOX_HELP)
    assert ctx.state.research_end == T0 + BAR_LEFT and ctx.state.research_idle is False
    assert result.status == "ok" and result.next_due == T0 + BAR_LEFT
    assert dev.swipes == []


def test_countdown_falls_back_to_the_button_duration_without_a_bar(tmp_path, monkeypatch):
    install(monkeypatch, bar=False)
    task, ctx, dev, names = make(tmp_path, [HOME, PANEL_IDLE, MENU, 40, 70, 46, HOME])
    task.run(ctx)
    assert ctx.state.research_end == T0 + DURATION and "research_help" not in names


def test_help_is_tapped_once_and_not_at_all_when_disabled(tmp_path, monkeypatch):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, [HOME, PANEL_IDLE, MENU, 40, 70, 46, 46, 46, HOME])
    task.run(ctx)
    assert names.count("research_help") == 1
    task, ctx, dev, names = make(tmp_path, [HOME, PANEL_IDLE, MENU, 40, 70, 46, HOME],
                                 cfg={"tap_help": False})
    task.run(ctx)
    assert "research_help" not in names and names.count("Research") == 1


def test_skips_max_and_locked_nodes_and_taps_the_first_available_top_to_bottom(tmp_path, monkeypatch):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, [HOME, PANEL_IDLE, MENU, 40, 70, 46, HOME])
    task.run(ctx)
    node_taps = [p for p, n in zip(dev.taps, names) if n == "tech_node"]
    assert len(node_taps) == 1 and inside(node_taps[0], NODE_BOXES[2])
    for i in (0, 1):  # MAX and locked
        assert not inside(node_taps[0], NODE_BOXES[i])


def test_swipe_then_find_when_nothing_is_available_on_screen(tmp_path, monkeypatch):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, [HOME, PANEL_IDLE, MENU, 41, 42, 70, 46, HOME])
    result = task.run(ctx)
    assert len(dev.swipes) == 1 and names.count("Research") == 1 and result.status == "ok"
    x1, y1, x2, y2, ms = dev.swipes[0]
    assert y1 > y2 and 150 < y2 and y1 < 1060  # drags up, inside the tree card


def test_a_swipe_that_does_not_move_the_tree_stops_the_search(tmp_path, monkeypatch):
    install(monkeypatch)
    # frame 41 is repeated after the swipe: the "tree" did not move
    task, ctx, dev, names = make(tmp_path, [HOME, PANEL_IDLE, MENU, 41, 41, 41, HOME, HOME])
    monkeypatch.setattr(screens, "tree_moved", lambda a, b: False)
    result = task.run(ctx)
    assert len(dev.swipes) == 1 and "tech_node" not in names and "Research" not in names
    assert result.status == "skipped" and ctx.state.research_idle is True


def test_swipes_are_bounded_by_max_swipes_then_it_gives_up(tmp_path, monkeypatch, caplog):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, [HOME, PANEL_IDLE, MENU, 41, 43, 44, 45, 45, 45, HOME],
                                 cfg={"max_swipes": 2})
    with caplog.at_level(logging.INFO, logger="test"):
        result = task.run(ctx)
    assert len(dev.swipes) == 2 and "tech_node" not in names
    assert "no research available" in caplog.text
    assert result.status == "skipped" and ctx.state.research_idle is True
    assert result.next_due == T0 + FALLBACK


def test_max_swipes_zero_never_swipes(tmp_path, monkeypatch):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, [HOME, PANEL_IDLE, MENU, 41, 43, HOME], cfg={"max_swipes": 0})
    task.run(ctx)
    assert dev.swipes == []


def test_short_cost_closes_the_popup_and_tries_the_next_node(tmp_path, monkeypatch):
    install(monkeypatch, popups={})
    # replenishing off: Ward popup is short -> X -> tree again -> Tool popup ok -> Research
    task, ctx, dev, names = make(tmp_path, [HOME, PANEL_IDLE, MENU, 40, POPUP_SHORT, 40, 70, 46, HOME],
                                 cfg={"max_replenish_per_day": 0})
    result = task.run(ctx)
    assert names == ["panel_open_tab", "queue_arrow", "menu_research_hex", "tech_node",
                     "dialog_close_x", "tech_node", "Research", "research_help"]
    assert inside(dev.taps[3], NODE_BOXES[2]) and inside(dev.taps[5], NODE_BOXES[3])
    assert result.status == "ok"


def test_short_cost_on_every_node_starts_nothing_and_never_taps_research(tmp_path, monkeypatch):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, [HOME, PANEL_IDLE, MENU, 40, POPUP_SHORT, 40, POPUP_SHORT,
                                            40, HOME], cfg={"max_swipes": 0, "max_replenish_per_day": 0})
    result = task.run(ctx)
    assert "Research" not in names and names.count("dialog_close_x") == 2
    assert result.status == "skipped" and ctx.state.research_idle is True


@pytest.mark.parametrize("popup_mark", [POPUP_NOBUTTON, POPUP_NOCOST])
def test_no_research_button_or_unreadable_cost_skips_the_node(tmp_path, monkeypatch, popup_mark):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, [HOME, PANEL_IDLE, MENU, 40, popup_mark, 40, HOME],
                                 cfg={"max_swipes": 0})
    task.run(ctx)
    assert "Research" not in names and "dialog_close_x" in names


def test_closing_the_popup_uses_back_when_there_is_no_x(tmp_path, monkeypatch):
    install(monkeypatch, close_x=False)
    task, ctx, dev, names = make(tmp_path, [HOME, PANEL_IDLE, MENU, 40, POPUP_SHORT, 40, HOME],
                                 cfg={"max_swipes": 0, "max_replenish_per_day": 0})
    task.run(ctx)
    assert dev.backs >= 1 and "dialog_close_x" not in names


def test_refused_node_tap_is_skipped_not_fatal(tmp_path, monkeypatch):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, [HOME, PANEL_IDLE, MENU, 40, 70, 46, HOME])
    # the gate refuses the first available node only (tech_node is exempt from the gem check, so
    # simulate another gate refusal such as an exhausted budget)
    original_check = ctx.gate._check
    ctx.gate._check = lambda target: ("simulated gate refusal" if target.name == "tech_node"
                                      and target.box == NODE_BOXES[2] else original_check(target))
    task.run(ctx)
    node_taps = [p for p, n in zip(dev.taps, names) if n == "tech_node"]
    assert len(node_taps) == 1 and inside(node_taps[0], NODE_BOXES[3])
    assert names.count("Research") == 1


# ------------------------------------------------------------------ never Finish / cancel / other buttons


@pytest.mark.parametrize("target", [
    Target("button", "Finish", BOX_RESEARCH, 1, ("Finish", "326")),
    Target("button", "Speedups", BOX_RESEARCH, 1, ("Speedups",)),
    Target("button", "Train", BOX_RESEARCH, 1, ("Train",)),
    Target("button", "Upgrade", BOX_RESEARCH, 1, ("Upgrade",)),
    Target("button", "Use", BOX_RESEARCH, 1, ("Use",)),
    Target("button", "Replenish All", BOX_RESEARCH, 1, ("Replenish All",)),
    Target("button", "Stop", BOX_RESEARCH, 1, ("Stop",)),
    Target("button", "Cancel", BOX_HELP, 1, ("-",)),
    Target("nav", "cancel_research", BOX_HELP, 1, ("-",)),
    Target("nav", "menu_upgrade_hex", BOX_HEX, 1, ("Upgrade",)),
    Target("nav", "dismiss_hand", BOX_HEX, 1),
    Target("nav", "reconnect_button", BOX_HEX, 1, ("Reconnect",)),
    Target("nav", "auto_join_button", BOX_HEX, 1),
    Target("mystery", "x", BOX_HEX, 1),
])
def test_tech_task_refuses_everything_but_its_own_targets(tmp_path, monkeypatch, target):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, [HOME])
    with pytest.raises(NavigationError):
        task._tap(ctx, target, "test")
    assert dev.taps == []


def test_a_parser_returning_finish_as_the_research_button_is_refused_before_any_tap(tmp_path, monkeypatch):
    install(monkeypatch)
    monkeypatch.setattr(screens, "parse_tech_popup", lambda f: TechPopup(
        "x", [object()], False, Target("button", "Finish", BOX_RESEARCH, f.id, ("Finish",)), DURATION,
        True, nav(f, "dialog_close_x", BOX_X)))
    task, ctx, dev, names = make(tmp_path, [HOME, PANEL_IDLE, MENU, 40, 70, HOME])
    result = task.run(ctx)
    assert "Finish" not in names and result.status == "aborted"


# ------------------------------------------------------------------ unknown screens


def test_unknown_screen_after_the_arrow_backs_out_without_another_tap(tmp_path, monkeypatch):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, [HOME, PANEL_IDLE, UNKNOWN, UNKNOWN, UNKNOWN, HOME])
    result = task.run(ctx)
    assert names == ["panel_open_tab", "queue_arrow"] and dev.backs >= 1
    assert result.status == "aborted" or result.status == "skipped"
    assert "menu_research_hex" not in names and dev.swipes == []


def test_unknown_screen_after_a_node_tap_aborts_without_research(tmp_path, monkeypatch):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, [HOME, PANEL_IDLE, MENU, 40, UNKNOWN, UNKNOWN, UNKNOWN, HOME])
    result = task.run(ctx)
    assert "Research" not in names and dev.backs >= 1 and result.status in ("aborted", "failed", "skipped")


def test_popup_still_open_after_research_aborts_and_never_taps_research_twice(tmp_path, monkeypatch):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, [HOME, PANEL_IDLE, MENU, 40, 70, 70, 70, HOME])
    result = task.run(ctx)
    assert names.count("Research") == 1 and result.status in ("aborted", "failed", "skipped")


# ------------------------------------------------------------------ row states


def test_busy_row_records_the_end_and_taps_only_navigation(tmp_path, monkeypatch):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, [HOME, PANEL_BUSY, HOME])
    result = task.run(ctx)
    assert ctx.state.research_end == T0 + BAR_LEFT
    assert set(names) <= {"panel_open_tab", "panel_close_tab"}
    assert result.status == "ok" and result.next_due == T0 + BAR_LEFT


def test_idle_row_clears_a_stale_end_time(tmp_path, monkeypatch):
    install(monkeypatch)
    st = State()
    st.research_end = T0 + timedelta(hours=5)
    task, ctx, dev, names = make(tmp_path, [HOME, PANEL_IDLE, MENU, 41, 41, HOME], state=st,
                                 cfg={"max_swipes": 0})
    task.run(ctx)
    assert st.research_end is None


def test_unknown_row_is_left_alone(tmp_path, monkeypatch):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, [HOME, PANEL_UNKNOWN, HOME])
    result = task.run(ctx)
    assert result.status == "skipped" and set(names) <= {"panel_open_tab", "panel_close_tab"}


def test_missing_row_fails_without_tapping_beyond_navigation(tmp_path, monkeypatch):
    install(monkeypatch)
    monkeypatch.setattr(screens, "parse_tech_row", lambda f: None)
    task, ctx, dev, names = make(tmp_path, [HOME, PANEL_IDLE, HOME])
    assert task.run(ctx).status == "failed"
    assert set(names) <= {"panel_open_tab", "panel_close_tab"}


def test_completed_row_collects_via_tick_then_building_then_starts(tmp_path, monkeypatch):
    install(monkeypatch, bubble=True)
    # panel(done) -tick-> city -building-> city -ensure_home ok-> open panel -> idle -> chain
    task, ctx, dev, names = make(tmp_path, [HOME, PANEL_DONE, HOME, HOME, PANEL_IDLE, MENU, 40, 70, 46,
                                            HOME])
    # after the building tap the device advances to a second HOME; the panel is then re-opened
    result = task.run(ctx)
    assert names[:3] == ["panel_open_tab", "queue_check", "building_at_camera"]
    assert "Research" in names and result.status == "ok"
    assert inside(dev.taps[2], BOX_BUILDING)


def test_completed_row_still_completed_after_collecting_does_not_tap_again(tmp_path, monkeypatch):
    install(monkeypatch, bubble=False)
    task, ctx, dev, names = make(tmp_path, [HOME, PANEL_DONE, HOME, HOME, PANEL_DONE, PANEL_DONE, HOME])
    result = task.run(ctx)
    assert names.count("queue_check") == 1 and "Research" not in names
    assert result.status == "aborted"


# ------------------------------------------------------------------ dry run / observe


def test_dry_run_stops_at_the_first_simulated_tap(tmp_path, monkeypatch):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, [HOME, PANEL_IDLE, MENU, 40], live=False)
    result = task.run(ctx)
    assert result.status == "dry_run_stopped" and dev.taps == [] and dev.swipes == []


def test_dry_run_swipe_is_simulated_and_sends_nothing(tmp_path, monkeypatch, caplog):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, [41], live=False)
    frame = dev.screenshot()
    from ksbot.navigation import DryRunStop
    with caplog.at_level(logging.INFO, logger="ksbot.gate"), pytest.raises(DryRunStop):
        from ksbot import navigation
        navigation.swipe(ctx, "test")
    assert dev.swipes == [] and "would swipe" in caplog.text
    assert frame is not None


def test_observe_only_has_no_gate_so_swipe_raises(tmp_path, monkeypatch):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, [41])
    ctx.gate = None
    from ksbot import navigation
    with pytest.raises(NavigationError):
        navigation.swipe(ctx, "test")
    assert dev.swipes == []


def test_swipe_through_the_task_gate_is_refused_off_the_tree(tmp_path, monkeypatch):
    install(monkeypatch)
    for m in (HOME, PANEL_IDLE, MENU, UNKNOWN, GET_MORE, POPUP_OK):
        task, ctx, dev, names = make(tmp_path, [m])
        dev.screenshot()
        assert ctx.gate.swipe(reason="t").refused and dev.swipes == []
    task, ctx, dev, names = make(tmp_path, [40])
    dev.screenshot()
    assert ctx.gate.swipe(reason="t").refused is None and len(dev.swipes) == 1


def test_stop_file_blocks_the_swipe_even_on_the_tree(tmp_path, monkeypatch):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, [40])
    dev.screenshot()
    (tmp_path / "STOP").write_text("")
    assert ctx.gate.swipe(reason="t").refused == "STOP file present" and dev.swipes == []


# ------------------------------------------------------------------ scheduling


def test_next_due_rules(tmp_path):
    cfg = config_from_dict({}, root=tmp_path)
    task = TechResearchTask(cfg)
    st = State()
    assert task.next_due(st, T0) == T0  # never ran
    st.task("tech_research").last_run = T0
    assert task.next_due(st, T0) is None
    st.research_end = T0 + timedelta(minutes=20)
    assert task.next_due(st, T0) == T0 + timedelta(minutes=20)
    st.research_idle = True
    assert task.next_due(st, T0) == T0 + timedelta(minutes=20)
    st.research_end = None
    assert task.next_due(st, T0) == T0 + FALLBACK


# ------------------------------------------------------------------ config / state / registry


def test_config_default_is_on_and_defaults(tmp_path):
    c = config_from_dict({})
    t = c.tasks.tech_research
    assert (t.enabled, t.max_swipes, t.tap_help, t.max_replenish_per_day) == (True, 4, True, 3)
    assert t.tabs == ("growth", "economy", "battle")


def test_shipped_config_has_tech_research_on_like_the_defaults():
    from pathlib import Path
    c = load_config(Path(__file__).resolve().parent.parent / "config.yml")
    t = c.tasks.tech_research
    assert t.enabled is True and t.max_swipes == 4 and t.max_replenish_per_day == 3


def test_config_override_and_validation():
    assert config_from_dict({}).tasks.tech_research.tabs == ("growth", "economy", "battle")
    c = config_from_dict({"tasks": {"tech_research": {"enabled": True, "max_swipes": 2, "tap_help": False,
                                                      "tabs": ["battle", "growth"]}}})
    assert c.tasks.tech_research.tabs == ("battle", "growth")
    assert (c.tasks.tech_research.enabled, c.tasks.tech_research.max_swipes,
            c.tasks.tech_research.tap_help) == (True, 2, False)
    for raw in ({"enabled": "yes"}, {"max_swipes": -1}, {"max_swipes": 5}, {"max_swipes": 9},
                {"tabs": []}, {"tabs": ["war"]}, {"tabs": ["growth", "growth"]}, {"tabs": "growth"},
                {"tabs": [1]}, {"max_swipes": "4"},
                {"max_swipes": True}, {"tap_help": 1}, {"bogus": 1},
                {"max_replenish_per_day": -1}, {"max_replenish_per_day": "5"},
                {"max_replenish_per_day": True}):
        with pytest.raises(ConfigError):
            config_from_dict({"tasks": {"tech_research": raw}})


def test_state_round_trip_and_old_files_load(tmp_path):
    st = State()
    st.research_end = T0 + timedelta(minutes=5)
    st.research_idle = True
    path = tmp_path / "state.json"
    st.save(path)
    again = State.load(path)
    assert again.research_end == st.research_end and again.research_idle is True
    old = State.from_dict({"queue_end": {}})
    assert old.research_end is None and old.research_idle is False


def test_registry_builds_tech_research_only_when_enabled_and_after_troop_training(tmp_path):
    off = config_from_dict({"tasks": {"tech_research": {"enabled": False}}}, root=tmp_path)
    assert "tech_research" not in [t.name for t in build_tasks(off)]
    names = [t.name for t in build_tasks(config_from_dict({}, root=tmp_path))]
    assert names.index("tech_research") == names.index("troop_training") + 1


def test_observe_records_the_tech_row_timer(tmp_path):
    from types import SimpleNamespace
    from test_runner import Screens, make as make_runner
    sc = Screens("HOME_PANEL_OPEN")
    sc.parse_tech_row = lambda frame: SimpleNamespace(state="busy", remaining=timedelta(minutes=12))
    r, clock, gate, config = make_runner(tmp_path, screens=sc, observe=True)
    r.run_cycle()
    assert r.state.research_end is not None
    sc.parse_tech_row = lambda frame: SimpleNamespace(state="idle", remaining=None)
    r.run_cycle()
    assert r.state.research_end is None


# ------------------------------------------------------------------ other tasks refuse the new targets

NEW_NAV = ("menu_research_hex", "tech_node", "research_help", "tech_growth_tab", "tech_economy_tab",
           "tech_battle_tab")


@pytest.mark.parametrize("name", NEW_NAV)
def test_troop_training_refuses_the_tech_nav_targets(tmp_path, name):
    from ksbot.tasks.troop_training import TroopTrainingTask
    task, ctx, dev, names = make(tmp_path, [HOME])
    t = TroopTrainingTask(ctx.config)
    with pytest.raises(NavigationError):
        t._tap(ctx, Target("nav", name, BOX_HEX, 1), "test")
    with pytest.raises(NavigationError):
        t._tap(ctx, Target("button", "Research", BOX_RESEARCH, 1, ("Research",)), "test")
    assert dev.taps == []


@pytest.mark.parametrize("target", [
    Target("nav", "menu_research_hex", BOX_HEX, 1), Target("nav", "tech_node", BOX_HEX, 1),
    Target("nav", "research_help", BOX_HELP, 1), Target("nav", "tech_growth_tab", BOX_HELP, 1),
    Target("nav", "tech_economy_tab", BOX_HELP, 1), Target("nav", "tech_battle_tab", BOX_HELP, 1),
    Target("button", "Research", BOX_RESEARCH, 1, ("Research",)),
    Target("button", "Train", BOX_RESEARCH, 1, ("Train",)),
    Target("button", "Finish", BOX_RESEARCH, 1, ("Finish",)),
])
def test_construction_refuses_the_tech_targets(tmp_path, target):
    from ksbot.tasks.construction import ConstructionTask
    task, ctx, dev, names = make(tmp_path, [HOME])
    with pytest.raises(NavigationError):
        ConstructionTask(ctx.config)._tap(ctx, target, "test")
    assert dev.taps == []


def test_construction_still_taps_its_own_targets(tmp_path):
    from ksbot.tasks.construction import ConstructionTask
    task, ctx, dev, names = make(tmp_path, [HOME])
    dev.screenshot()
    t = Target("button", "Upgrade", (100, 100, 100, 50), dev.last_frame.id, ("Upgrade",))
    ConstructionTask(ctx.config)._tap(ctx, t, "test")
    assert len(dev.taps) == 1


# ------------------------------------------------------------------ several trees


def test_growth_has_nothing_so_economy_is_tried_and_researched(tmp_path, monkeypatch):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, [HOME, PANEL_IDLE, MENU, 41, 100, 70, 46, HOME],
                                 cfg={"max_swipes": 0, "tabs": ["growth", "economy", "battle"]})
    result = task.run(ctx)
    assert names[3:] == ["tech_economy_tab", "tech_node", "Research", "research_help"], names
    assert result.status == "ok" and ctx.state.research_end == T0 + BAR_LEFT
    assert dev.swipes == []


def test_growth_and_economy_empty_then_battle_is_researched(tmp_path, monkeypatch):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, [HOME, PANEL_IDLE, MENU, 41, 101, 110, 70, 46, HOME],
                                 cfg={"max_swipes": 0, "tabs": ["growth", "economy", "battle"]})
    task.run(ctx)
    assert names[3:] == ["tech_economy_tab", "tech_battle_tab", "tech_node", "Research",
                         "research_help"], names


def test_nothing_on_any_tree_logs_it_goes_to_fallback_and_taps_nothing_more(tmp_path, monkeypatch, caplog):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, [HOME, PANEL_IDLE, MENU, 41, 101, 111, HOME],
                                 cfg={"max_swipes": 0, "tabs": ["growth", "economy", "battle"]})
    with caplog.at_level(logging.INFO, logger="test"):
        result = task.run(ctx)
    assert "no research available on any tree" in caplog.text
    assert "tech_node" not in names and "Research" not in names and dev.swipes == []
    assert result.status == "skipped" and ctx.state.research_idle is True
    assert result.next_due == T0 + FALLBACK


def test_swipe_budget_is_per_tab_and_bounded(tmp_path, monkeypatch):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, [HOME, PANEL_IDLE, MENU, 41, 43, 44, 101, 102, 103, 111, 112,
                                            113, HOME],
                                 cfg={"max_swipes": 2, "tabs": ["growth", "economy", "battle"]})
    task.run(ctx)
    assert len(dev.swipes) == 6 and names.count("tech_node") == 0  # 2 per tab, within the cap of 12
    assert names.count("tech_economy_tab") == 1 and names.count("tech_battle_tab") == 1


def test_tree_opening_on_the_wanted_tab_taps_no_tab(tmp_path, monkeypatch):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, [HOME, PANEL_IDLE, MENU, 100, 70, 46, HOME],
                                 cfg={"tabs": ["economy", "growth"]})
    task.run(ctx)
    assert names[3:] == ["tech_node", "Research", "research_help"], names


def test_tree_opening_on_economy_taps_growth_first_by_default_order(tmp_path, monkeypatch):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, [HOME, PANEL_IDLE, MENU, 100, 40, 70, 46, HOME],
                                 cfg={"tabs": ["growth", "economy", "battle"]})
    task.run(ctx)
    assert names[3] == "tech_growth_tab" and "tech_economy_tab" not in names


def test_a_tab_that_did_not_change_is_not_tapped_again(tmp_path, monkeypatch):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, [HOME, PANEL_IDLE, MENU, 41, 41, HOME],
                                 cfg={"max_swipes": 0, "tabs": ["growth", "economy"]})
    result = task.run(ctx)
    assert names.count("tech_economy_tab") == 1 and "tech_node" not in names
    assert result.status == "skipped"


def test_blocked_or_short_nodes_on_one_tab_fall_through_to_the_next_tab(tmp_path, monkeypatch):
    install(monkeypatch)
    # Growth: Ward blocked (no button), Tool short; then Economy node researched
    task, ctx, dev, names = make(tmp_path, [HOME, PANEL_IDLE, MENU, 40, POPUP_NOBUTTON, 40, POPUP_SHORT,
                                            40, 100, 70, 46, HOME],
                                 cfg={"max_swipes": 0, "tabs": ["growth", "economy"], "max_replenish_per_day": 0})
    task.run(ctx)
    assert names[3:] == ["tech_node", "dialog_close_x", "tech_node", "dialog_close_x",
                         "tech_economy_tab", "tech_node", "Research", "research_help"], names


def test_unknown_screen_after_a_tab_tap_backs_out(tmp_path, monkeypatch):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, [HOME, PANEL_IDLE, MENU, 41, UNKNOWN, UNKNOWN, UNKNOWN, HOME],
                                 cfg={"max_swipes": 0, "tabs": ["growth", "economy"]})
    result = task.run(ctx)
    assert "Research" not in names and dev.backs >= 1 and result.status in ("aborted", "skipped")


# ------------------------------------------------------------------ short cost: Research -> Get More -> Replenish All
# Frames: 40 tree, 71 short popup, 60 Get More dialog, 70 popup with the cost met, 46 tree + bar.
HEAD = ["panel_open_tab", "queue_arrow", "menu_research_hex", "tech_node"]
OPEN = [HOME, PANEL_IDLE, MENU, 40]


def test_short_cost_replenish_all_then_research_again_and_help(tmp_path, monkeypatch):
    install(monkeypatch)
    # dialog closes by itself after Replenish All and the popup shows the cost met
    task, ctx, dev, names = make(tmp_path, OPEN + [71, 60, 70, 46, HOME])
    result = task.run(ctx)
    assert names == HEAD + ["Research", "Replenish All", "Research", "research_help"]
    assert inside(dev.taps[5], BOX_REPLENISH) and inside(dev.taps[4], BOX_RESEARCH)
    assert result.status == "ok" and ctx.state.research_end == T0 + BAR_LEFT
    assert ctx.state.counter("research_replenish", T0.date()) == 1


def test_short_cost_dialog_stays_open_after_replenish_is_closed_with_its_x_then_research(tmp_path, monkeypatch):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, OPEN + [71, 60, 60, 70, 46, HOME])
    result = task.run(ctx)
    assert names == HEAD + ["Research", "Replenish All", "dialog_close_x", "Research", "research_help"]
    assert result.status == "ok" and names.count("Replenish All") == 1


def test_short_cost_still_short_after_replenish_closes_the_popup_and_tries_the_next_node(tmp_path, monkeypatch):
    install(monkeypatch)
    # Ward: short -> Get More -> Replenish -> popup still short -> X -> tree -> Tool popup ok -> Research
    task, ctx, dev, names = make(tmp_path, OPEN + [71, 60, 71, 40, 70, 46, HOME])
    result = task.run(ctx)
    assert names == HEAD + ["Research", "Replenish All", "dialog_close_x", "tech_node", "Research",
                            "research_help"], names
    assert names.count("Replenish All") == 1  # the second node was met, no second replenish
    assert inside(dev.taps[3], NODE_BOXES[2]) and inside(dev.taps[7], NODE_BOXES[3])
    assert result.status == "ok"


def test_at_most_one_replenish_all_per_node_attempt_even_if_still_short(tmp_path, monkeypatch):
    install(monkeypatch)
    # both nodes short: the first Replenish All does not help, the second node is only skipped
    task, ctx, dev, names = make(tmp_path, OPEN + [71, 60, 71, 40, 71, 40, HOME],
                                 cfg={"max_swipes": 0})
    result = task.run(ctx)
    assert names.count("Research") == 1 and names.count("Replenish All") == 1
    assert ctx.state.counter("research_replenish", T0.date()) == 1
    assert result.status == "skipped" and ctx.state.research_idle is True


def test_daily_cap_reached_skips_the_node_without_tapping_research_or_get_more(tmp_path, monkeypatch):
    install(monkeypatch)
    st = State()
    st.bump("research_replenish", T0.date(), 3)  # research already used its 3 today
    task, ctx, dev, names = make(tmp_path, OPEN + [71, 40, 70, 46, HOME], state=st,
                                 cfg={"max_replenish_per_day": 3})
    task.run(ctx)
    assert "Replenish All" not in names and names.count("Research") == 1  # only the met node
    assert st.counter("research_replenish", T0.date()) == 3


def test_the_cap_counts_todays_research_replenishes_only(tmp_path, monkeypatch):
    install(monkeypatch)
    st = State()
    st.bump("research_replenish", (T0 - timedelta(days=1)).date(), 50)
    st.bump("research_replenish_failed", (T0 - timedelta(days=1)).date(), 1)
    task, ctx, dev, names = make(tmp_path, OPEN + [71, 60, 70, 46, HOME], state=st)
    task.run(ctx)
    assert names.count("Replenish All") == 1


def test_cap_zero_never_replenishes(tmp_path, monkeypatch):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, OPEN + [71, 40, 71, 40, HOME],
                                 cfg={"max_replenish_per_day": 0, "max_swipes": 0})
    result = task.run(ctx)
    assert "Replenish All" not in names and "Research" not in names
    assert result.status == "skipped"


def test_replenish_counter_is_bumped_on_the_tap(tmp_path, monkeypatch):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, OPEN + [71, 60, 71, 40, HOME], cfg={"max_swipes": 0})
    task.run(ctx)
    assert ctx.state.counter("research_replenish", T0.date()) == 1


def test_research_tap_on_short_cost_showing_an_unknown_dialog_backs_out_and_taps_nothing_more(tmp_path, monkeypatch):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, OPEN + [71, UNKNOWN, UNKNOWN, UNKNOWN, HOME])
    result = task.run(ctx)
    assert names == HEAD + ["Research"] and dev.backs >= 1
    assert "Replenish All" not in names and result.status in ("aborted", "failed", "skipped")


def test_research_tap_on_short_cost_with_no_screen_change_closes_the_popup_and_goes_on(tmp_path, monkeypatch):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, OPEN + [71, 71, 40, 70, 46, HOME])
    task.run(ctx)
    assert "Replenish All" not in names and names.count("dialog_close_x") == 1
    assert names[4:] == ["Research", "dialog_close_x", "tech_node", "Research", "research_help"], names


def test_get_more_without_a_replenish_button_is_closed_and_the_node_skipped(tmp_path, monkeypatch):
    install(monkeypatch, replenish_btn=False)
    task, ctx, dev, names = make(tmp_path, OPEN + [71, 60, 71, 40, HOME], cfg={"max_swipes": 0})
    task.run(ctx)
    assert "Replenish All" not in names and "dialog_close_x" in names
    assert ctx.state.counter("research_replenish", T0.date()) == 0


def test_unparsed_get_more_dialog_is_closed_with_back_and_nothing_is_tapped(tmp_path, monkeypatch):
    install(monkeypatch, get_more_ok=False, close_x=True)
    task, ctx, dev, names = make(tmp_path, OPEN + [71, 60, 60, 71, 40, HOME], cfg={"max_swipes": 0})
    task.run(ctx)
    assert "Replenish All" not in names and dev.backs >= 1


def test_unknown_screen_after_replenish_all_aborts_with_no_further_taps(tmp_path, monkeypatch):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, OPEN + [71, 60, UNKNOWN, UNKNOWN, UNKNOWN, HOME])
    result = task.run(ctx)
    assert names == HEAD + ["Research", "Replenish All"] and dev.backs >= 1
    assert result.status in ("aborted", "skipped", "failed")


def test_still_short_popup_is_not_researched_after_replenish_and_research_is_tapped_once_per_node(tmp_path, monkeypatch):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, OPEN + [71, 60, 71, 71, 71, HOME], cfg={"max_swipes": 0})
    task.run(ctx)
    assert names.count("Research") == 1 and names.count("Replenish All") == 1


def test_no_research_button_means_no_replenish_flow_and_the_go_button_is_never_tapped(tmp_path, monkeypatch):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, OPEN + [POPUP_NOBUTTON, 40, POPUP_NOBUTTON, 40, HOME],
                                 cfg={"max_swipes": 0})
    task.run(ctx)
    assert "Research" not in names and "Replenish All" not in names and "Go" not in names
    assert names.count("dialog_close_x") == 2


@pytest.mark.parametrize("target", [
    Target("button", "Finish", BOX_REPLENISH, 1, ("Finish", "326")),
    Target("button", "Speedups", BOX_REPLENISH, 1, ("Speedups",)),
    Target("button", "Use", BOX_REPLENISH, 1, ("Use",)),
    Target("button", "Go", BOX_REPLENISH, 1, ("Go",)),
    Target("button", "Buy", BOX_REPLENISH, 1, ("Buy",)),
    Target("button", "Stop", BOX_REPLENISH, 1, ("Stop",)),
    Target("button", "Cancel", BOX_HELP, 1, ("-",)),
    Target("button", "Upgrade", BOX_REPLENISH, 1, ("Upgrade",)),
])
def test_even_inside_the_replenish_flow_only_replenish_all_and_research_pass(tmp_path, monkeypatch, target):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, [HOME])
    with pytest.raises(NavigationError):
        task._tap(ctx, target, "test", allow_replenish=True)
    assert dev.taps == []


def test_replenish_all_is_refused_outside_the_shortfall_flow_and_allowed_inside(tmp_path, monkeypatch):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, [HOME])
    dev.screenshot()
    t = Target("button", "Replenish All", BOX_REPLENISH, dev.last_frame.id, ("Replenish All",))
    with pytest.raises(NavigationError):
        task._tap(ctx, t, "test")
    assert dev.taps == []
    task._tap(ctx, t, "test", allow_replenish=True)
    assert len(dev.taps) == 1


def test_a_gem_priced_replenish_button_is_still_stopped_by_the_gate(tmp_path, monkeypatch):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, OPEN + [71, 60, 71, 40, HOME], cfg={"max_swipes": 0})
    ctx.gate.gem_check = lambda img, box: box == BOX_REPLENISH
    task.run(ctx)
    assert "Replenish All" not in names


def test_dry_run_stops_at_the_research_tap_on_a_short_cost(tmp_path, monkeypatch):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, OPEN + [71], live=False)
    result = task.run(ctx)
    assert result.status == "dry_run_stopped" and dev.taps == []


def test_troop_training_and_construction_refuse_the_tech_replenish_entry_points(tmp_path):
    from ksbot.tasks.troop_training import TroopTrainingTask
    task, ctx, dev, names = make(tmp_path, [HOME])
    t = Target("button", "Replenish All", BOX_REPLENISH, 1, ("Replenish All",))
    with pytest.raises(NavigationError):
        TroopTrainingTask(ctx.config)._tap(ctx, t, "test")
    assert dev.taps == []


# ------------------------------------------------------------------ own budget, stop when it does not help


def test_construction_budget_does_not_limit_research_and_research_does_not_touch_it(tmp_path, monkeypatch):
    install(monkeypatch)
    st = State()
    st.bump("replenish", T0.date(), 99)  # construction used a lot
    task, ctx, dev, names = make(tmp_path, OPEN + [71, 60, 70, 46, HOME], state=st)
    task.run(ctx)
    assert names.count("Replenish All") == 1
    assert st.counter("replenish", T0.date()) == 99  # untouched
    assert st.counter("research_replenish", T0.date()) == 1


def test_research_budget_does_not_touch_constructions_counter(tmp_path, monkeypatch):
    install(monkeypatch)
    task, ctx, dev, names = make(tmp_path, OPEN + [71, 60, 71, 40, HOME], cfg={"max_swipes": 0})
    task.run(ctx)
    assert ctx.state.counter("replenish", T0.date()) == 0


def test_replenish_that_did_not_help_stops_replenishing_for_the_rest_of_the_run_on_every_tab(tmp_path, monkeypatch):
    install(monkeypatch)
    # Growth: Ward short -> Replenish -> still short; Tool short (no replenish, skipped); Economy
    # node short (no replenish, skipped); Battle node short (skipped). Research never tapped again.
    task, ctx, dev, names = make(tmp_path, [HOME, PANEL_IDLE, MENU, 40, 71, 60, 71, 40, 71, 40, 100, 71,
                                            100, 71, 100, 110, 71, 110, HOME],
                                 cfg={"max_swipes": 0, "tabs": ["growth", "economy", "battle"]})
    result = task.run(ctx)
    assert names.count("Replenish All") == 1 and names.count("Research") == 1, names
    assert "research_help" not in names and result.status == "skipped"
    assert ctx.state.counter("research_replenish_failed", T0.date()) == 1


def test_failed_flag_blocks_replenish_in_a_later_run_the_same_day_but_not_the_next_day(tmp_path, monkeypatch):
    install(monkeypatch)
    st = State()
    st.bump("research_replenish_failed", T0.date(), 1)
    task, ctx, dev, names = make(tmp_path, OPEN + [71, 40, 71, 40, HOME], state=st, cfg={"max_swipes": 0})
    task.run(ctx)
    assert "Research" not in names and "Replenish All" not in names
    st2 = State()
    st2.bump("research_replenish_failed", (T0 - timedelta(days=1)).date(), 1)
    task, ctx, dev, names = make(tmp_path, OPEN + [71, 60, 70, 46, HOME], state=st2)
    task.run(ctx)
    assert names.count("Replenish All") == 1


def test_a_replenish_that_helped_clears_the_failed_flag(tmp_path, monkeypatch):
    install(monkeypatch)
    st = State()
    task, ctx, dev, names = make(tmp_path, OPEN + [71, 60, 70, 46, HOME], state=st)
    task.run(ctx)
    assert st.counter("research_replenish_failed", T0.date()) == 0
    assert st.counter("research_replenish", T0.date()) == 1
