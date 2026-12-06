"""Tech Research screens: parsers on DERIVED fixtures (layout only, built from the user's
non-native screenshots by tools/make_tech_fixtures.py) plus synthetic variants, the real TapGate
on them, and the bounded swipe.

Native captures of these screens do not exist yet: the tests that need one skip with the list in
tests/fixtures/README.md. Never tune region constants to the derived images alone.
"""
import logging
import random
from datetime import datetime, timedelta
from pathlib import Path

import cv2
import numpy as np
import pytest

from ksbot import regions as R
from ksbot import screens as S
from ksbot.device import FakeDevice, TapGate
from ksbot.model import Frame
from ksbot.safety import BUTTON_ALLOWLIST, NAV_TARGETS, Budget, canonical_label
from ksbot.screens import Screen
from ksbot.vision import boxes_overlap, find_text, gem_icon_in_region, ocr

FIX = Path(__file__).parent / "fixtures"
DERIVED = FIX / "derived"
NOW = datetime(2026, 12, 4, 12, 0, 0)


def load_img(path: Path) -> np.ndarray:
    img = cv2.imread(str(path))
    assert img is not None, path
    return img


def derived_img(name: str) -> np.ndarray:
    return load_img(DERIVED / f"{name}.png")


def frame(img: np.ndarray, fid: int = 1) -> Frame:
    return Frame(img, fid, NOW)


def derived(name: str, fid: int = 1) -> Frame:
    return frame(derived_img(name), fid)


def native_or_skip(name: str) -> Frame:
    path = FIX / f"{name}.png"
    if not path.exists():
        pytest.skip(f"native fixture {name}.png missing: capture it with `python kingshot.py shot "
                    f"{name}` (720x1280) and copy it to tests/fixtures/ (see tests/fixtures/README.md)")
    return frame(load_img(path))


def real_gate(tmp_path, img, *, live=True, budget=None):
    dev = FakeDevice([img])
    gate = TapGate(dev, live=live, stop_file=tmp_path / "STOP", budget=budget or Budget(100, 1000),
                   gem_check=gem_icon_in_region, shots_dir=tmp_path / "shots",
                   rng=random.Random(1), logger=logging.getLogger("test"))
    return dev, gate


def inside(point, box):
    x, y, w, h = box
    return x <= point[0] <= x + w and y <= point[1] <= y + h


# ------------------------------------------------------------------ identification


@pytest.mark.parametrize("name,expected", [
    ("tech_panel_idle", Screen.HOME_PANEL_OPEN),
    ("tech_academy_menu", Screen.BUILDING_MENU),
    ("tech_tree", Screen.TECH_TREE),
    ("tech_tree_in_progress", Screen.TECH_TREE),
    ("tech_node_popup", Screen.TECH_NODE_POPUP),
])
def test_derived_tech_fixtures_identify(name, expected):
    assert S.identify(derived(name)) is expected


@pytest.mark.parametrize("path", sorted(p for p in FIX.glob("*.png") if not p.name.startswith("tech_"))
                         + sorted(p for p in DERIVED.glob("*.png") if not p.name.startswith("tech_")),
                         ids=lambda p: p.name)
def test_no_other_fixture_is_mistaken_for_the_tech_screens(path):
    assert S.identify(frame(load_img(path))) not in (Screen.TECH_TREE, Screen.TECH_NODE_POPUP)


def test_other_tab_selected_is_still_the_tree_but_has_no_nodes_and_offers_the_growth_tab():
    img = derived_img("tech_tree").copy()
    tan = img[112, 270].copy()
    cream = img[112, 60].copy()
    img[100:130, 55:85] = tan  # the tab-colour patch left of "Growth" turns tan ...
    img[100:130, 268:296] = cream  # ... and the one left of "Economy" turns cream
    f = frame(img)
    assert S.identify(f) is Screen.TECH_TREE
    assert S.selected_tab(img, ocr(img)) == "economy"
    assert len(S.find_tech_nodes(f)) == 6  # nodes are read on whichever tab is selected
    tab = S.find_growth_tab(f)
    assert tab.name == "tech_growth_tab" and tab.box[0] < 140 < tab.box[0] + tab.box[2]
    assert not boxes_overlap(tab.box, find_text(ocr(img), r"^economy$")[0].box)


def test_growth_tab_not_offered_when_growth_is_selected_or_off_the_tree():
    assert S.find_growth_tab(derived("tech_tree")) is None
    assert S.selected_tab(derived_img("tech_tree"), ocr(derived_img("tech_tree"))) == "growth"
    for name in ("tech_node_popup", "tech_panel_idle", "tech_academy_menu"):
        assert S.find_growth_tab(derived(name)) is None


def test_new_nav_targets_and_research_button_are_allowlisted_only_by_name():
    assert {"menu_research_hex", "tech_node", "research_help", "tech_growth_tab"} <= NAV_TARGETS
    assert "Research" in BUTTON_ALLOWLIST and canonical_label("Research") == "Research"
    for bad in ("Finish", "Speedups", "Cancel", "-", "Researching", "Help"):
        assert bad not in BUTTON_ALLOWLIST


# ------------------------------------------------------------------ growth panel row


def test_tech_row_idle_with_arrow_on_the_derived_panel():
    row = S.parse_tech_row(derived("tech_panel_idle"))
    assert row.state == "idle" and row.label == "Tech Research" and row.remaining is None
    assert row.arrow is not None and row.arrow.name == "queue_arrow" and row.check is None
    assert row.arrow.box[1] > 780  # below the "Tech Research" header, not the Archer row


def test_tech_row_absent_without_the_panel():
    assert S.parse_tech_row(derived("tech_tree")) is None


def test_tech_row_busy_reads_the_countdown():
    # Paint "Idle" out and a countdown in: cheaper than a second fixture, same parser path.
    img = derived_img("tech_panel_idle").copy()
    x, y, w, h = 195, 828, 60, 30
    bg = img[y - 4, x].copy()
    img[y:y + h, x:x + w] = bg
    cv2.putText(img, "01:02:03", (170, 850), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2)
    row = S.parse_tech_row(frame(img))
    assert row.state == "busy" and row.remaining == timedelta(hours=1, minutes=2, seconds=3)


# ------------------------------------------------------------------ Academy hex menu


def test_research_hex_found_above_its_label_on_the_academy_menu():
    f = derived("tech_academy_menu")
    t = S.parse_research_hex(f)
    assert t.kind == "nav" and t.name == "menu_research_hex" and t.frame_id == f.id
    res = find_text(ocr(f.image), r"^research$")[0]
    upg = S.parse_upgrade_hex(f)
    assert t.box[1] + t.box[3] <= res.box[1] + 4  # the hex is above the label
    assert not boxes_overlap(t.box, res.box) and not boxes_overlap(t.box, upg.box)
    assert t.box[0] > upg.box[0] + upg.box[2]  # right of Upgrade


def test_research_hex_not_offered_without_the_research_label_or_on_other_screens():
    assert S.parse_research_hex(derived("tech_tree")) is None
    assert S.parse_research_hex(derived("tech_panel_idle")) is None
    assert S.parse_research_hex(derived("building_menu_train")) is None  # Train menu: no Research
    img = derived_img("tech_academy_menu").copy()
    img[770:810, 425:545] = img[770, 420]  # blank the label
    assert S.parse_research_hex(frame(img)) is None


def test_upgrade_hex_of_the_academy_menu_is_unchanged_and_distinct():
    f = derived("tech_academy_menu")
    up, res = S.parse_upgrade_hex(f), S.parse_research_hex(f)
    assert up.name == "menu_upgrade_hex" and not boxes_overlap(up.box, res.box)


def test_gate_taps_the_research_hex_inside_its_box(tmp_path):
    f = derived("tech_academy_menu")
    dev, gate = real_gate(tmp_path, f.image)
    f = dev.screenshot()
    t = S.parse_research_hex(f)
    out = gate.tap(t, reason="test")
    assert out.refused is None, out.refused
    assert inside(dev.taps[0], t.box)


# ------------------------------------------------------------------ tree nodes


def test_nodes_top_to_bottom_left_to_right_with_levels_and_states():
    nodes = S.find_tech_nodes(derived("tech_tree"))
    assert [(n.level, n.max_level, n.state) for n in nodes] == [
        (None, None, "max"), (None, None, "max"), (None, None, "max"),
        (2, 3, "available"), (1, 3, "available"), (0, 3, "available")]
    assert [n.box[0] < 200 for n in nodes[:2]] == [True, False]  # left, then right
    assert [n.box[0] < 200 for n in nodes[3:5]] == [True, False]
    ys = [n.box[1] for n in nodes]
    assert ys == sorted(ys)
    assert nodes[3].name.startswith("Ward")


def test_only_available_nodes_carry_a_tap_target_inside_their_hex():
    f = derived("tech_tree")
    for n in S.find_tech_nodes(f):
        if n.state != "available":
            assert n.target is None
            continue
        t = n.target
        assert t.kind == "nav" and t.name == "tech_node" and t.frame_id == f.id
        assert t.texts == (f"{n.level}/{n.max_level}",)
        x, y, w, h = t.box
        assert n.box[0] <= x and x + w <= n.box[0] + n.box[2]
        assert n.box[1] <= y and y + h <= n.box[1] + n.box[3]


def test_locked_node_is_detected_by_colour_and_never_offered():
    img = derived_img("tech_tree").copy()
    x, y, w, h = 60, 650, 170, 200  # the Ward Expansion hex (badge text stays readable)
    patch = cv2.cvtColor(img[y:y + h, x:x + w], cv2.COLOR_BGR2GRAY)
    img[y:y + h, x:x + w] = cv2.cvtColor(patch, cv2.COLOR_GRAY2BGR)
    nodes = S.find_tech_nodes(frame(img))
    ward = next(n for n in nodes if n.name.startswith("Ward"))
    assert ward.state == "locked" and ward.target is None
    assert [n.state for n in nodes].count("available") == 2


def test_nodes_cut_off_by_the_bottom_bar_are_partial_not_offered():
    # The in-progress fixture has the bar: a node whose hex dips under it must not be offered.
    nodes = S.find_tech_nodes(derived("tech_tree_in_progress"))
    bar_top = R.TECH_BAR_AREA[1]
    for n in nodes:
        if n.state == "available":
            assert n.box[1] + n.box[3] <= bar_top
    assert [n.state for n in nodes if n.level is not None] == ["available"] * 3
    # a tree scrolled so that Ward / Camp sit under the tab row: their hexes are cut off
    img = derived_img("tech_tree").copy()
    shifted = np.roll(img, -560, axis=0)
    shifted[:R.TECH_TREE_TOP] = img[:R.TECH_TREE_TOP]
    nodes2 = S.find_tech_nodes(frame(shifted))
    cut = [n for n in nodes2 if n.name.startswith(("Ward", "Camp"))]
    assert cut and all(n.state == "partial" and n.target is None for n in cut)


def test_no_nodes_on_other_screens():
    for name in ("tech_node_popup", "tech_panel_idle", "tech_academy_menu"):
        assert S.find_tech_nodes(derived(name)) == []


def test_node_tap_passes_the_real_gate_even_where_the_icon_looks_like_a_gem(tmp_path):
    img = derived_img("tech_tree")
    dev, gate = real_gate(tmp_path, img)
    f = dev.screenshot()
    results = {n.name.split()[0]: gate.tap(n.target, reason="test").refused
               for n in S.find_tech_nodes(f) if n.target is not None}
    # Camp Expansion's blue-armoured knight looks like a gem to the detector. tech_node is exempt
    # from that check (nodes carry no price), so every available node is accepted.
    assert results and all(refused is None for refused in results.values()), results


def test_tech_node_is_exempt_only_from_the_gem_check(tmp_path):
    from ksbot.device import GEM_EXEMPT_NAV_TARGETS
    assert "tech_node" in GEM_EXEMPT_NAV_TARGETS
    # the other gate checks still apply: a STOP file refuses the node tap
    img = derived_img("tech_tree")
    dev, gate = real_gate(tmp_path, img)
    f = dev.screenshot()
    target = next(n.target for n in S.find_tech_nodes(f) if n.target is not None)
    gate.stop_file.write_text("stop")
    out = gate.tap(target, reason="test")
    assert out.refused and "STOP" in out.refused


# ------------------------------------------------------------------ node popup


def test_popup_cost_rows_title_button_and_close():
    f = derived("tech_node_popup")
    p = S.parse_tech_popup(f)
    assert p.title.lower().startswith("tool enhancement")
    assert len(p.costs) == 5 and all(c.ok for c in p.costs) and not p.shortfall
    assert (p.costs[0].have, p.costs[0].need) == (11_800_000, 73_000)
    assert p.finish_seen
    assert p.research_button.kind == "button" and p.research_button.name == "Research"
    assert p.duration == timedelta(minutes=24, seconds=23)
    assert p.close_x is not None and p.close_x.name == "dialog_close_x"


def test_popup_research_button_never_overlaps_finish():
    f = derived("tech_node_popup")
    p = S.parse_tech_popup(f)
    finish = find_text(ocr(f.image), r"^finish")[0]
    assert not boxes_overlap(p.research_button.box, finish.box)
    assert p.research_button.box[0] > finish.box[0] + finish.box[2]
    assert not any("finish" in t.lower() or "326" in t for t in p.research_button.texts)


def test_popup_red_cost_is_a_shortfall():
    img = derived_img("tech_node_popup").copy()
    tok = next(t for t in ocr(img) if t.text.startswith("3.3M"))
    x, y, w, h = tok.box
    region = img[y:y + h, x:x + w]
    dark = cv2.cvtColor(region, cv2.COLOR_BGR2GRAY) < 120
    region[dark] = (0, 0, 230)
    p = S.parse_tech_popup(frame(img))
    assert p.shortfall
    assert p.research_button is not None  # still offered by the parser; the task refuses on shortfall


def test_popup_have_below_need_is_a_shortfall():
    img = derived_img("tech_node_popup").copy()
    tok = next(t for t in ocr(img) if t.text.startswith("167,738"))
    x, y, w, h = tok.box
    img[y - 2:y + h + 2, x - 2:x + w + 2] = img[y - 6, x]
    cv2.putText(img, "100/840", (x, y + h - 4), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (40, 40, 40), 2)
    p = S.parse_tech_popup(frame(img))
    assert p.shortfall and any(not c.ok for c in p.costs)


def test_popup_label_hidden_falls_back_to_the_teal_body_with_clock_evidence():
    img = derived_img("tech_node_popup").copy()
    seed = next(t for t in ocr(img) if t.text == "Research")
    x, y, w, h = seed.box
    teal = img[y - 6, x + w // 2].copy()
    img[y - 2:y + h + 2, x - 4:x + w + 4] = teal  # label painted out
    p = S.parse_tech_popup(frame(img))
    assert p.research_button is not None and p.research_button.name == "Research"
    assert p.duration == timedelta(minutes=24, seconds=23)


def test_popup_without_a_teal_button_offers_none():
    img = derived_img("tech_node_popup").copy()
    box = S.parse_tech_popup(frame(img)).research_button.box
    x, y, w, h = box
    img[y:y + h, x:x + w] = (150, 150, 150)  # greyed out
    assert S.parse_tech_popup(frame(img)).research_button is None


def test_popup_research_tap_passes_the_real_gate_and_finish_never_does(tmp_path):
    f = derived("tech_node_popup")
    dev, gate = real_gate(tmp_path, f.image)
    f = dev.screenshot()
    p = S.parse_tech_popup(f)
    assert gate.tap(p.research_button, reason="test").refused is None
    assert inside(dev.taps[0], p.research_button.box)
    finish = find_text(ocr(f.image), r"^finish")[0]
    assert not inside(dev.taps[0], finish.box)
    from ksbot.model import Target
    for name in ("Finish", "Speedups"):
        bad = Target("button", name, (70, 940, 270, 85), f.id, (name, "326"))
        assert gate.tap(bad, reason="test").refused is not None
    assert len(dev.taps) == 1


def test_popup_close_x_passes_the_gate(tmp_path):
    dev, gate = real_gate(tmp_path, derived_img("tech_node_popup"))
    f = dev.screenshot()
    x = S.parse_tech_popup(f).close_x
    assert gate.tap(x, reason="test").refused is None


def test_popup_parser_none_on_other_screens():
    for name in ("tech_tree", "tech_panel_idle", "tech_academy_menu"):
        assert S.parse_tech_popup(derived(name)) is None


# ------------------------------------------------------------------ research-in-progress bar


def test_bar_name_countdown_and_help_button_right_of_the_red_cancel():
    f = derived("tech_tree_in_progress")
    bar = S.parse_research_bar(f)
    assert bar.remaining == timedelta(minutes=24, seconds=20)
    assert bar.name.replace(" ", "").lower().startswith("toolenhancement")
    h = bar.help_button
    assert h.kind == "nav" and h.name == "research_help" and h.texts == ("Help",)
    assert h.box[0] >= R.TECH_BAR_HELP_MIN_X
    assert h.box[1] >= R.TECH_BAR_AREA[1]


def test_bar_absent_on_the_plain_tree_and_elsewhere():
    assert S.parse_research_bar(derived("tech_tree")) is None
    assert S.parse_research_bar(derived("tech_node_popup")) is None


def test_bar_without_a_teal_help_button_returns_no_target():
    img = derived_img("tech_tree_in_progress").copy()
    x, y, w, h = S.parse_research_bar(frame(img)).help_button.box
    img[y:y + h, x:x + w] = (150, 150, 150)
    assert S.parse_research_bar(frame(img)).help_button is None


def test_help_tap_passes_the_gate_inside_the_button_and_far_from_the_cancel(tmp_path):
    dev, gate = real_gate(tmp_path, derived_img("tech_tree_in_progress"))
    f = dev.screenshot()
    h = S.parse_research_bar(f).help_button
    assert gate.tap(h, reason="test").refused is None
    assert dev.taps[0][0] > 400  # the red "-" cancel button sits at x ~ 130


# ------------------------------------------------------------------ swipe


def test_tree_moved_true_for_a_scrolled_tree_false_for_the_same_frame():
    a, b = derived("tech_tree"), derived("tech_tree_in_progress")
    assert S.tree_moved(a, b) and not S.tree_moved(a, derived("tech_tree", 2))


def test_swipe_sent_on_the_tree_inside_the_fixed_region(tmp_path):
    dev, gate = real_gate(tmp_path, derived_img("tech_tree"))
    dev.screenshot()
    out = gate.swipe(reason="test")
    assert out.sent and out.refused is None
    (x1, y1, x2, y2, ms), = dev.swipes
    j = R.TECH_SWIPE_JITTER
    assert abs(x1 - 250) <= j and abs(x2 - 250) <= j
    assert abs(y1 - R.TECH_SWIPE_FROM[1]) <= j and abs(y2 - R.TECH_SWIPE_TO[1]) <= j
    assert 150 < y2 < y1 < R.TECH_BAR_AREA[1] and ms == R.TECH_SWIPE_MS
    assert dev.taps == [] and gate.budget._cycle == 1


def test_swipe_is_a_simulation_in_dry_run(tmp_path, caplog):
    dev, gate = real_gate(tmp_path, derived_img("tech_tree"), live=False)
    dev.screenshot()
    with caplog.at_level(logging.INFO, logger="test"):
        out = gate.swipe(reason="test")
    assert out.simulated and not out.sent and dev.swipes == []
    assert "would swipe" in caplog.text


ALL_OTHER_IMAGES = ["tech_node_popup", "tech_academy_menu", "tech_panel_idle", "building_menu_train",
                    "training_screen_hand", "training_in_progress"]


@pytest.mark.parametrize("name", ALL_OTHER_IMAGES)
def test_swipe_refused_on_derived_non_tree_screens(tmp_path, name):
    dev, gate = real_gate(tmp_path, derived_img(name))
    dev.screenshot()
    out = gate.swipe(reason="test")
    assert out.refused and "tech tree" in out.refused and dev.swipes == []


@pytest.mark.parametrize("path", sorted(p for p in FIX.glob("*.png") if not p.name.startswith("tech_t")),
                         ids=lambda p: p.name)
def test_swipe_refused_on_every_native_fixture(tmp_path, path):
    dev, gate = real_gate(tmp_path, load_img(path))
    dev.screenshot()
    assert gate.swipe(reason="test").refused and dev.swipes == []


@pytest.mark.parametrize("screen", [s for s in Screen if s is not Screen.TECH_TREE],
                         ids=lambda s: s.name)
def test_swipe_refused_for_every_other_screen_identity(tmp_path, monkeypatch, screen):
    dev, gate = real_gate(tmp_path, derived_img("tech_tree"))
    dev.screenshot()
    monkeypatch.setattr(S, "identify", lambda f: screen)
    out = gate.swipe(reason="test")
    assert out.refused and dev.swipes == []


def test_swipe_refused_when_stop_file_exists(tmp_path):
    dev, gate = real_gate(tmp_path, derived_img("tech_tree"))
    dev.screenshot()
    (tmp_path / "STOP").write_text("")
    out = gate.swipe(reason="test")
    assert out.refused == "STOP file present" and dev.swipes == []


def test_swipe_refused_without_a_frame(tmp_path):
    dev, gate = real_gate(tmp_path, derived_img("tech_tree"))
    assert gate.swipe(reason="test").refused == "no frame"


def test_swipe_counts_in_the_tap_budget_and_has_a_hard_cap(tmp_path):
    dev, gate = real_gate(tmp_path, derived_img("tech_tree"), budget=Budget(3, 100))
    dev.screenshot()
    assert [gate.swipe(reason="t").refused for _ in range(4)] == [None, None, None,
                                                                   "cycle budget exhausted (3)"]
    dev, gate = real_gate(tmp_path, derived_img("tech_tree"), budget=Budget(100, 1000,
                                                                            max_swipes_per_cycle=2))
    dev.screenshot()
    outs = [gate.swipe(reason="t").refused for _ in range(3)]
    assert outs[:2] == [None, None] and "swipe cap" in outs[2]
    gate.budget.new_cycle()
    assert gate.swipe(reason="t").refused is None


# ------------------------------------------------------------------ native captures (skipped until they exist)


NATIVE = {
    "tech_panel_idle": Screen.HOME_PANEL_OPEN,
    "tech_academy_menu": Screen.BUILDING_MENU,
    "tech_academy_menu_hand": Screen.BUILDING_MENU,
    "tech_tree": Screen.TECH_TREE,
    "tech_tree_scrolled": Screen.TECH_TREE,
    "tech_tree_in_progress": Screen.TECH_TREE,
    "tech_node_popup": Screen.TECH_NODE_POPUP,
    "tech_node_popup_short": Screen.TECH_NODE_POPUP,
    "tech_node_popup_locked": Screen.TECH_NODE_POPUP,
}


@pytest.mark.parametrize("name", sorted(NATIVE))
def test_native_capture_identifies(name):
    assert S.identify(native_or_skip(name)) is NATIVE[name]


def test_native_tree_has_available_and_max_nodes():
    nodes = S.find_tech_nodes(native_or_skip("tech_tree"))
    assert any(n.state == "available" for n in nodes) and any(n.state == "max" for n in nodes)


def test_native_popup_short_cost_is_a_shortfall():
    p = S.parse_tech_popup(native_or_skip("tech_node_popup_short"))
    assert p.shortfall


def test_native_tech_row_completed_has_a_check():
    row = S.parse_tech_row(native_or_skip("tech_row_completed"))
    assert row.state == "completed" and row.check is not None


# ------------------------------------------------------------------ backing out (navigation.ensure_home)


@pytest.mark.parametrize("name", ["tech_tree", "tech_tree_in_progress", "tech_node_popup"])
def test_ensure_home_backs_out_of_the_tech_screens_with_only_safe_taps(tmp_path, name):
    from ksbot import navigation
    from ksbot.tasks.base import Context
    img = derived_img(name)
    dev = FakeDevice([img, derived_img("tech_panel_idle")], advance_on_tap=True)
    gate = TapGate(dev, live=True, stop_file=tmp_path / "STOP", budget=Budget(100, 1000),
                   gem_check=gem_icon_in_region, shots_dir=tmp_path / "shots", rng=random.Random(1))
    ctx = Context(device=dev, gate=gate, config=None, state=None, log=logging.getLogger("test"),
                  live=True, now=lambda: NOW, sleep=lambda s: None, rng=random.Random(2))
    with pytest.raises(navigation.NavigationError):  # the 2nd frame is the open panel: closes it, then runs out of frames
        navigation.ensure_home(ctx)
    x, y = dev.taps[0]
    if name == "tech_node_popup":
        assert inside((x, y), S.parse_tech_popup(frame(img)).close_x.box)
    else:
        assert x < 120 and y < 100  # the back arrow; never the Help button / red cancel at the bottom
    assert dev.swipes == []
