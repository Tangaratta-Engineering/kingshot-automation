"""The growth-panel tabs use a margin-free gem check (blue scenery behind them must not block them)."""
import cv2
import numpy as np

from ksbot.device import TIGHT_GEM_NAV_TARGETS
from ksbot.vision import gem_icon_in_region, gem_icon_inside_box

from pathlib import Path

FIX = Path(__file__).parent / "fixtures" / "panel_tab_pond_background.png"
TAB = (0, 500, 33, 100)  # the grey side tab, with a blue pond right behind it


def _img():
    im = cv2.imread(str(FIX))
    assert im is not None
    return im


def test_margin_check_misfires_on_pond_but_inside_check_does_not():
    im = _img()
    assert gem_icon_in_region(im, TAB) is True        # the old behaviour: refused
    assert gem_icon_inside_box(im, TAB) is False      # the tab itself holds no gem


def test_a_gem_inside_the_tab_box_is_still_caught():
    im = _img().copy()
    blue = cv2.cvtColor(np.uint8([[[108, 220, 230]]]), cv2.COLOR_HSV2BGR)[0, 0].tolist()
    cv2.rectangle(im, (8, 540), (24, 556), blue, -1)  # 17x17 gem-blue patch inside the box
    assert gem_icon_inside_box(im, TAB) is True


def test_inside_check_fails_safe_on_bad_boxes():
    im = _img()
    assert gem_icon_inside_box(im, (0, 0, 0, 0)) is True
    assert gem_icon_inside_box(im, (5000, 5000, 10, 10)) is True


def test_only_the_two_panel_tabs_use_the_tight_check():
    assert TIGHT_GEM_NAV_TARGETS == {"panel_open_tab", "panel_close_tab"}
