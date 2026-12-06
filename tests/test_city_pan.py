"""TapGate.pan (the one city drag) and navigation.pan_to."""
import logging
import random

import cv2
import numpy as np
import pytest

from ksbot import navigation, regions as R, screens
from ksbot.citymap import MappedBuilding, Panorama
from ksbot.config import config_from_dict
from ksbot.device import FakeDevice, TapGate
from ksbot.model import Frame
from ksbot.navigation import DryRunStop, NavigationError
from ksbot.safety import Budget
from ksbot.screens import Screen
from ksbot.state import State
from ksbot.tasks.base import Context
from test_citymap import TOWN, frame_at


class CityDevice(FakeDevice):
    """A fake device whose camera moves when it is dragged: view shift = gain * finger travel."""

    def __init__(self, start, gain=0.85):
        super().__init__([frame_at(*start, animate=False)])
        self.cam = list(start)
        self.gain = gain

    def _show(self):
        x = int(max(0, min(TOWN.shape[1] - 720, self.cam[0])))
        y = int(max(0, min(TOWN.shape[0] - 1280, self.cam[1])))
        self._frames = [frame_at(x, y)]
        self._index = 0

    def screenshot(self):
        self._show()
        return super().screenshot()

    def _send_swipe(self, x1, y1, x2, y2, duration_ms):
        self.swipes.append((x1, y1, x2, y2, duration_ms))
        self.cam[0] = max(0, min(TOWN.shape[1] - 720, self.cam[0] + self.gain * (x1 - x2)))
        self.cam[1] = max(0, min(TOWN.shape[0] - 1280, self.cam[1] + self.gain * (y1 - y2)))


def make(tmp_path, dev, *, live=True, budget=None, screen=Screen.HOME, monkeypatch=None):
    monkeypatch.setattr(screens, "identify", lambda f: screen)
    gate = TapGate(dev, live=live, stop_file=tmp_path / "STOP", budget=budget or Budget(100, 1000),
                   gem_check=lambda i, b: False, shots_dir=tmp_path / "s", rng=random.Random(1))
    ctx = Context(device=dev, gate=gate, config=config_from_dict({}, root=tmp_path), state=State(),
                  log=logging.getLogger("t"), live=live, now=None, sleep=lambda s: None,
                  rng=random.Random(2))
    return ctx, gate


def pano():
    p = Panorama()
    p.canvas = TOWN.copy()
    p.mask = np.full(TOWN.shape[:2], 255, np.uint8)
    return p


# ---------------------------------------------------------------- the gate
def test_pan_drags_opposite_to_the_view_inside_the_safe_area(tmp_path, monkeypatch):
    dev = CityDevice((300, 400))
    dev.screenshot()
    ctx, gate = make(tmp_path, dev, monkeypatch=monkeypatch)
    out = gate.pan(200, -100, reason="t")
    assert out.sent
    x1, y1, x2, y2, ms = dev.swipes[0]
    assert x1 > x2 and y1 < y2  # the view moves right and up, so the finger goes left and down
    assert ms == R.CITY_PAN_MS


@pytest.mark.parametrize("dx,dy", [(380, 380), (-380, 380), (380, -380), (-380, -380), (0, 380)])
def test_pan_endpoints_stay_in_the_town_area(tmp_path, monkeypatch, dx, dy):
    dev = CityDevice((300, 400))
    dev.screenshot()
    _, gate = make(tmp_path, dev, budget=Budget(100, 1000, max_swipes_per_cycle=50),
                   monkeypatch=monkeypatch)
    for _ in range(20):
        assert gate.pan(dx, dy, reason="t").sent
    for x1, y1, x2, y2, _ in dev.swipes:
        for x, y in ((x1, y1), (x2, y2)):
            assert 40 <= x <= 560 and 150 <= y <= 1050, (x, y)


@pytest.mark.parametrize("dx,dy,why", [(381, 0, "too long"), (0, -500, "too long"), (0, 0, "nothing"),
                                       (1.5, 3, "whole"), (True, 3, "whole"), ("5", 0, "whole")])
def test_pan_refuses_bad_distances(tmp_path, monkeypatch, dx, dy, why):
    dev = CityDevice((300, 400))
    dev.screenshot()
    _, gate = make(tmp_path, dev, monkeypatch=monkeypatch)
    out = gate.pan(dx, dy, reason="t")
    assert out.refused and not dev.swipes


@pytest.mark.parametrize("screen", [s for s in Screen if s != Screen.HOME])
def test_pan_is_refused_on_every_other_screen(tmp_path, monkeypatch, screen):
    dev = CityDevice((300, 400))
    dev.screenshot()
    _, gate = make(tmp_path, dev, screen=screen, monkeypatch=monkeypatch)
    assert gate.pan(50, 50, reason="t").refused and not dev.swipes


def test_pan_honours_stop_file_budget_and_no_frame(tmp_path, monkeypatch):
    dev = CityDevice((300, 400))
    ctx, gate = make(tmp_path, dev, monkeypatch=monkeypatch)
    assert gate.pan(90, 90, reason="t").refused  # no frame yet
    dev.screenshot()
    (tmp_path / "STOP").write_text("x")
    assert gate.pan(90, 90, reason="t").refused
    (tmp_path / "STOP").unlink()
    gate.budget = Budget(100, 1000, max_swipes_per_cycle=2)
    assert gate.pan(90, 90, reason="t").sent and gate.pan(90, 90, reason="t").sent
    assert gate.pan(90, 90, reason="t").refused  # swipe cap


def test_dry_run_pan_sends_nothing(tmp_path, monkeypatch):
    dev = CityDevice((300, 400))
    dev.screenshot()
    ctx, gate = make(tmp_path, dev, live=False, monkeypatch=monkeypatch)
    out = gate.pan(90, 90, reason="t")
    assert out.simulated and not dev.swipes
    with pytest.raises(DryRunStop):
        navigation.pan(ctx, 90, 90, "t")


# ---------------------------------------------------------------- the navigator
@pytest.mark.parametrize("start,target,gain", [((300, 400), (1200, 1200), 0.85),
                                               ((1000, 1300), (200, 300), 1.0),
                                               ((500, 500), (900, 1250), 0.6)])
def test_pan_to_reaches_the_building(tmp_path, monkeypatch, start, target, gain):
    dev = CityDevice(start, gain)
    ctx, _ = make(tmp_path, dev, monkeypatch=monkeypatch)
    building = MappedBuilding("Barracks", target[0] + 360, target[1] + 640, 1)
    loc = navigation.pan_to(ctx, pano(), building, tolerance=45)
    assert abs(loc.x - target[0]) <= 60 and abs(loc.y - target[1]) <= 60
    assert len(dev.swipes) <= 8


def test_pan_to_is_a_no_op_when_already_there(tmp_path, monkeypatch):
    dev = CityDevice((600, 700))
    ctx, _ = make(tmp_path, dev, monkeypatch=monkeypatch)
    navigation.pan_to(ctx, pano(), MappedBuilding("X", 960, 1340, 1))
    assert not dev.swipes


def test_pan_to_gives_up_when_lost(tmp_path, monkeypatch):
    dev = FakeDevice([(np.random.default_rng(1).normal(60, 70, (1280, 720, 3))).clip(0, 255).astype(np.uint8)])
    ctx, _ = make(tmp_path, dev, monkeypatch=monkeypatch)
    with pytest.raises(NavigationError, match="lost"):
        navigation.pan_to(ctx, pano(), MappedBuilding("X", 1500, 1500, 1))


def test_pan_to_gives_up_when_the_view_does_not_move(tmp_path, monkeypatch):
    dev = CityDevice((300, 400), gain=0.0)
    ctx, _ = make(tmp_path, dev, monkeypatch=monkeypatch)
    with pytest.raises(NavigationError, match="stopped before|did not reach"):
        navigation.pan_to(ctx, pano(), MappedBuilding("X", 1500, 1500, 1), max_steps=4)
    assert 1 <= len(dev.swipes) <= 4  # a drag that moves nothing is given up on early


def test_pan_to_accepts_a_building_the_view_cannot_centre(tmp_path, monkeypatch):
    # the building sits near the bottom edge of the town: the camera stops at the edge, building on screen
    dev = CityDevice((300, 900))
    ctx, _ = make(tmp_path, dev, monkeypatch=monkeypatch)
    edge = TOWN.shape[0] - 1280  # 1320: the lowest the camera can go
    building = MappedBuilding("Mine", 660, edge + 900, 1)  # needs the camera at y=1500 to centre
    loc = navigation.pan_to(ctx, pano(), building)
    assert abs(loc.y - edge) <= 3


def test_pan_to_refuses_when_the_edge_hides_the_building(tmp_path, monkeypatch):
    dev = CityDevice((300, 900))
    ctx, _ = make(tmp_path, dev, monkeypatch=monkeypatch)
    edge = TOWN.shape[0] - 1280
    building = MappedBuilding("Mine", 660, edge + 1275, 1)  # under the bottom bar even at the edge
    with pytest.raises(NavigationError, match="stopped"):
        navigation.pan_to(ctx, pano(), building)


# ---------------------------------------------------------------- review fixes
def test_pan_must_be_long_enough_not_to_read_as_a_tap(tmp_path, monkeypatch):
    dev = CityDevice((300, 400))
    dev.screenshot()
    _, gate = make(tmp_path, dev, monkeypatch=monkeypatch)
    for dx, dy in [(1, 0), (30, 20), (79, 79), (0, -60)]:
        assert gate.pan(dx, dy, reason="t").refused
    assert gate.pan(80, 0, reason="t").sent
    x1, y1, x2, y2, _ = dev.swipes[-1]
    assert ((x1 - x2) ** 2 + (y1 - y2) ** 2) ** 0.5 >= 60  # even after jitter


def test_pan_to_never_commands_a_tiny_drag(tmp_path, monkeypatch):
    dev = CityDevice((300, 400))
    ctx, _ = make(tmp_path, dev, monkeypatch=monkeypatch)
    navigation.pan_to(ctx, pano(), MappedBuilding("X", 300 + 360 + 60, 400 + 640, 1), tolerance=45)
    assert dev.swipes and all(max(abs(a - c), abs(b - d)) >= 60 for a, b, c, d, _ in dev.swipes)


def test_pan_to_rejects_a_camera_placed_on_unmapped_ground(tmp_path, monkeypatch):
    dev = CityDevice((300, 400))
    ctx, _ = make(tmp_path, dev, monkeypatch=monkeypatch)
    small = Panorama()
    small.canvas = TOWN[:200, :200].copy()  # the panorama knows almost nothing
    small.mask = np.full((200, 200), 255, np.uint8)
    with pytest.raises(NavigationError, match="lost"):
        navigation.pan_to(ctx, small, MappedBuilding("X", 100, 100, 1))


def test_a_repeated_pattern_is_refused_not_guessed():
    from ksbot.citymap import locate
    tile = (np.random.default_rng(5).normal(110, 40, (260, 260, 3))).clip(0, 255).astype(np.uint8)
    cv2.circle(tile, (60, 70), 25, (250, 20, 20), -1)
    cv2.rectangle(tile, (150, 150), (230, 220), (20, 250, 20), -1)
    canvas = np.tile(tile, (6, 6, 1))  # the same 260 px block repeated
    frame = canvas[100:1380, 100:820].copy()
    assert locate(canvas, frame) is None
