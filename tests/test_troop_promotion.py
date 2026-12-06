"""The promotion branch of the troop task, driven through the real TapGate with stub screens."""
from datetime import timedelta

import pytest

from ksbot import screens
from ksbot.screens import PromotionInfo, Requirement, Screen, TroopTier
from test_troop_training import (BOX_HEX, HOME, MENU, PROG, T0, TRAIN, btn, install, make, nav,
                                 SCREEN_NAME)

PROMO = 81
TRAIN2 = 74  # the training screen again, after a tier hex was selected
BOX_TIER = lambda i: (52 + 133 * i, 655, 90, 90)  # noqa: E731
BOX_ARROW_BTN = (618, 529, 65, 58)
BOX_PROMOTION = (375, 860, 285, 83)
CFG = {"tasks": {"troop_training": {"promote": True, "infantry": True, "cavalry": False,
                                    "archer": False}}}


def setup(monkeypatch, *, tiers=((6538, True), (3379, True), (50, False)), arrow=True,
          dialog=None):
    install(monkeypatch)
    SCREEN_NAME[PROMO] = "PROMOTION"
    SCREEN_NAME[TRAIN2] = "TRAINING"
    if not hasattr(Screen, "PROMOTION"):
        raise AssertionError("Screen.PROMOTION missing")
    monkeypatch.setattr(screens, "identify", lambda f: getattr(Screen, SCREEN_NAME[int(f.image[0, 0, 0])]))
    monkeypatch.setattr(screens, "parse_troop_tiers", lambda f: [
        TroopTier(i + 1, c, p, nav(f, "troop_tier", BOX_TIER(i))) for i, (c, p) in enumerate(tiers)])
    monkeypatch.setattr(screens, "find_promote_button",
                        lambda f: nav(f, "troop_promote_arrow", BOX_ARROW_BTN) if arrow else None)

    def parse_dialog(f):
        if dialog is not None:
            return dialog(f)
        return PromotionInfo([Requirement("", 17300000, 38064, True)], False, 366,
                             timedelta(hours=2, minutes=8, seconds=25),
                             btn(f, "Promotion", BOX_PROMOTION), nav(f, "dialog_close_x", (648, 274, 36, 36)))

    monkeypatch.setattr(screens, "parse_promotion_dialog", parse_dialog, raising=False)


FRAMES = [HOME, 20, MENU, TRAIN, TRAIN2, PROMO, PROG, HOME]


def test_promotes_the_lowest_promotable_tier(tmp_path, monkeypatch):
    setup(monkeypatch)
    task, ctx, dev, names = make(tmp_path, FRAMES, cfg=CFG)
    result = task.run(ctx)
    assert names[:2] == ["panel_open_tab", "queue_arrow"]
    seq = names[names.index("Train"):]
    assert seq[:4] == ["Train", "troop_tier", "troop_promote_arrow", "Promotion"]
    assert seq.count("Train") == 1  # only the menu hex; the training Train button is never tapped
    assert dev.taps[names.index("troop_tier")][0] in range(52, 142)  # tier I's hex
    assert ctx.state.training_end["infantry"] > T0
    assert "infantry" not in ctx.state.training_idle
    assert result.status == "ok"


def test_skips_a_tier_without_the_arrow_and_one_below_the_minimum(tmp_path, monkeypatch):
    setup(monkeypatch, tiers=((6538, False), (30, True), (3379, True)))
    cfg = {"tasks": {"troop_training": {**CFG["tasks"]["troop_training"], "promote_min_troops": 100}}}
    task, ctx, dev, names = make(tmp_path, FRAMES, cfg=cfg)
    task.run(ctx)
    tier_tap = dev.taps[names.index("troop_tier")]
    assert tier_tap[0] in range(52 + 266, 52 + 266 + 90)  # the third hex, not the first or second


def test_nothing_to_promote_trains_as_before(tmp_path, monkeypatch):
    setup(monkeypatch, tiers=((6538, False), (3379, False)))
    task, ctx, dev, names = make(tmp_path, [HOME, 20, MENU, TRAIN, PROG, HOME], cfg=CFG)
    task.run(ctx)
    assert "troop_tier" not in names and "Promotion" not in names
    assert names.count("Train") == 2  # the hex and the training button


def test_promotion_is_off_by_default(tmp_path, monkeypatch):
    setup(monkeypatch)
    called = []
    monkeypatch.setattr(screens, "parse_troop_tiers", lambda f: called.append(1) or [])
    task, ctx, dev, names = make(tmp_path, [HOME, 20, MENU, TRAIN, PROG, HOME])
    task.run(ctx)
    assert not called and "Promotion" not in names


def test_missing_arrow_aborts_without_training(tmp_path, monkeypatch):
    setup(monkeypatch, arrow=False)
    task, ctx, dev, names = make(tmp_path, FRAMES, cfg=CFG)
    task.run(ctx)
    assert "troop_promote_arrow" not in names and "Promotion" not in names
    assert names.count("Train") == 1  # never trains a tier it just selected


@pytest.mark.parametrize("bad", ["shortfall", "no_costs", "zero_qty", "no_button"])
def test_bad_dialogs_abort_without_tapping_promotion(tmp_path, monkeypatch, bad):
    def dialog(f):
        costs = [Requirement("", 10, 5, True)]
        kw = dict(costs=costs, shortfall=False, quantity=10, duration=timedelta(hours=1),
                  promote_button=btn(f, "Promotion", BOX_PROMOTION), close_x=None)
        if bad == "shortfall":
            kw["shortfall"] = True
        elif bad == "no_costs":
            kw["costs"] = []
        elif bad == "zero_qty":
            kw["quantity"] = 0
        else:
            kw["promote_button"] = None
        return PromotionInfo(**kw)

    setup(monkeypatch, dialog=dialog)
    task, ctx, dev, names = make(tmp_path, FRAMES, cfg=CFG)
    task.run(ctx)
    assert "Promotion" not in names
    assert "infantry" not in ctx.state.training_end


def test_unexpected_screen_after_the_arrow_aborts(tmp_path, monkeypatch):
    setup(monkeypatch)
    task, ctx, dev, names = make(tmp_path, [HOME, 20, MENU, TRAIN, TRAIN2, 50, 50, 50, HOME], cfg=CFG)
    task.run(ctx)
    assert "Promotion" not in names


def test_the_task_refuses_finish_and_speedups_even_if_a_parser_returned_them(tmp_path, monkeypatch):
    from ksbot.navigation import NavigationError
    setup(monkeypatch)
    task, ctx, dev, names = make(tmp_path, FRAMES, cfg=CFG)
    frame = dev.screenshot()
    for name in ("Finish", "Speedups", "Use", "Upgrade"):
        with pytest.raises(NavigationError, match="refused"):
            task._tap(ctx, btn(frame, name, BOX_PROMOTION), "test")


def test_gate_exempts_only_the_tier_hex_from_the_gem_colour_check(tmp_path, monkeypatch):
    setup(monkeypatch)
    task, ctx, dev, names = make(tmp_path, FRAMES, cfg=CFG)
    frame = dev.screenshot()
    ctx.gate.gem_check = lambda image, box: True  # everything "looks like a gem"
    assert ctx.gate._check(nav(frame, "troop_tier", BOX_TIER(0))) is None
    assert ctx.gate._check(nav(frame, "troop_promote_arrow", BOX_ARROW_BTN)) is not None
    assert ctx.gate._check(btn(frame, "Promotion", BOX_PROMOTION)) is not None
    ctx.gate.gem_check = lambda image, box: False
    assert ctx.gate._check(btn(frame, "Promotion", BOX_PROMOTION)) is None
    assert ctx.gate._check(btn(frame, "Finish", BOX_PROMOTION)) is not None


def test_a_promoting_row_is_a_busy_row_not_an_unknown_one():
    from ksbot.screens import _BUSY_WORD
    assert _BUSY_WORD.search("Promoting") and _BUSY_WORD.search("Training")
