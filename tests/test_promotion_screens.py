"""Troop promotion parsers on the real 720x1280 captures in tests/fixtures/promotion/."""
from datetime import datetime, timedelta
from pathlib import Path

import cv2
import pytest

from ksbot import screens
from ksbot.model import Frame
from ksbot.safety import deny_reason
from ksbot.screens import Screen

FIX = Path(__file__).parent / "fixtures" / "promotion"


def load(name):
    return Frame(cv2.imread(str(FIX / name)), 1, datetime.now())


def test_screens_are_identified():
    assert screens.identify(load("stable_menu_idle.png")) == Screen.BUILDING_MENU
    assert screens.identify(load("tier_select_stable.png")) == Screen.TRAINING
    assert screens.identify(load("promotion_dialog.png")) == Screen.PROMOTION
    assert screens.identify(load("promoting_in_progress.png")) == Screen.TRAINING_IN_PROGRESS


def test_tiers_counts_and_arrows():
    tiers = screens.parse_troop_tiers(load("tier_select_stable.png"))
    assert [t.tier for t in tiers] == [1, 2, 3, 4, 5]
    assert [t.count for t in tiers] == [6538, 3379, 2451, 10449, 347]
    assert [t.promotable for t in tiers] == [True, True, True, True, False]
    assert all(t.hex.kind == "nav" and t.hex.name == "troop_tier" for t in tiers)
    assert all(deny_reason(t.hex) is None for t in tiers)


def test_tiers_empty_off_the_training_screen():
    assert screens.parse_troop_tiers(load("stable_menu_idle.png")) == []
    assert screens.parse_troop_tiers(load("promotion_dialog.png")) == []


def test_promote_button_only_when_enabled():
    arrow = screens.find_promote_button(load("tier_select_stable.png"))
    assert arrow is not None and arrow.name == "troop_promote_arrow"
    x, y, w, h = arrow.box
    assert 600 <= x and x + w <= 700 and 500 <= y and y + h <= 610
    assert screens.find_promote_button(load("promoting_in_progress.png")) is None  # greyed out
    assert screens.find_promote_button(load("stable_menu_idle.png")) is None


def test_promotion_dialog_costs_quantity_and_button():
    d = screens.parse_promotion_dialog(load("promotion_dialog.png"))
    assert d is not None and not d.shortfall
    assert [(c.have, c.need) for c in d.costs] == [(17300000, 38064), (13700000, 36234),
                                                   (1400000, 7320), (347691, 1830)]
    assert d.quantity == 366
    assert d.duration == timedelta(hours=2, minutes=8, seconds=25)
    b = d.promote_button
    assert b is not None and b.kind == "button" and b.name == "Promotion"
    x, y, w, h = b.box
    assert x >= 360 and y >= 850 and x + w <= 670  # the right-hand teal button, not Finish
    assert deny_reason(b) is None
    assert d.close_x is not None


def test_promotion_dialog_not_parsed_elsewhere():
    assert screens.parse_promotion_dialog(load("tier_select_stable.png")) is None


def test_the_finish_gem_button_is_never_a_target():
    d = screens.parse_promotion_dialog(load("promotion_dialog.png"))
    fx = (60, 860, 285, 83)  # the orange Finish button in this capture
    bx, by, bw, bh = d.promote_button.box
    assert bx >= fx[0] + fx[2]  # entirely to the right of Finish


def test_in_progress_reads_the_promoting_countdown():
    p = screens.parse_training_in_progress(load("promoting_in_progress.png"))
    assert p is not None and p.troop == "cavalry"
    assert p.remaining == timedelta(hours=2, minutes=7, seconds=55)
