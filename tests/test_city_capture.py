"""The panorama sweep, driven against a fake town."""
import numpy as np
import pytest

from ksbot import citymap_capture
from ksbot.citymap import Panorama
from ksbot.navigation import DryRunStop, NavigationError
from test_city_pan import CityDevice, make
from test_citymap import TOWN, frame_at


def test_sweep_covers_the_whole_town(tmp_path, monkeypatch):
    dev = CityDevice((600, 900), gain=0.85)
    ctx, gate = make(tmp_path, dev, monkeypatch=monkeypatch)
    from ksbot.safety import Budget
    gate.budget = Budget(500, 5000, max_swipes_per_cycle=400)
    pano = Panorama()
    n = citymap_capture.sweep(ctx, pano, step=300)
    assert 20 <= n <= 120
    h, w = pano.canvas.shape[:2]
    assert w >= TOWN.shape[1] * 0.97 and h >= TOWN.shape[0] * 0.97  # the whole town
    # the panorama can place a frame from anywhere in the town
    for pos in [(0, 0), (1280, 1320), (700, 400)]:
        loc = pano.locate(frame_at(*pos))
        assert loc is not None


def test_sweep_stops_on_the_stop_file(tmp_path, monkeypatch):
    dev = CityDevice((600, 900))
    ctx, gate = make(tmp_path, dev, monkeypatch=monkeypatch)
    (tmp_path / "STOP").write_text("x")
    with pytest.raises(NavigationError, match="refused"):
        citymap_capture.sweep(ctx, Panorama())
    assert not dev.swipes


def test_sweep_in_dry_run_moves_nothing(tmp_path, monkeypatch):
    dev = CityDevice((600, 900))
    ctx, _ = make(tmp_path, dev, live=False, monkeypatch=monkeypatch)
    with pytest.raises(DryRunStop):
        citymap_capture.sweep(ctx, Panorama())
    assert not dev.swipes


def test_sweep_caps_frames(tmp_path, monkeypatch):
    dev = CityDevice((600, 900))
    ctx, gate = make(tmp_path, dev, monkeypatch=monkeypatch)
    from ksbot.safety import Budget
    gate.budget = Budget(500, 5000, max_swipes_per_cycle=400)
    with pytest.raises(NavigationError, match="frame cap"):
        citymap_capture.sweep(ctx, Panorama(), max_frames=5)


def test_sweep_rejects_a_bad_step(tmp_path, monkeypatch):
    dev = CityDevice((600, 900))
    ctx, _ = make(tmp_path, dev, monkeypatch=monkeypatch)
    for step in (50, 400, True):
        with pytest.raises(NavigationError):
            citymap_capture.sweep(ctx, Panorama(), step=step)


def test_sweep_stops_when_the_camera_is_lost(tmp_path, monkeypatch):
    class Lost(CityDevice):
        def screenshot(self):
            self._frames = [(np.random.default_rng(len(self.swipes)).normal(60, 70, (1280, 720, 3)))
                            .clip(0, 255).astype(np.uint8)] if self.swipes else [frame_at(*self.cam)]
            self._index = 0
            return super(CityDevice, self).screenshot()

    dev = Lost((600, 900))
    ctx, gate = make(tmp_path, dev, monkeypatch=monkeypatch)
    with pytest.raises(NavigationError, match="lost"):
        citymap_capture.sweep(ctx, Panorama())


def test_sweep_refuses_a_frame_that_is_not_the_plain_city(tmp_path, monkeypatch):
    from ksbot import screens
    dev = CityDevice((600, 900))
    ctx, gate = make(tmp_path, dev, monkeypatch=monkeypatch)
    monkeypatch.setattr(screens, "identify", lambda f: screens.Screen.BUILDING_MENU)
    with pytest.raises(NavigationError, match="plain city"):
        citymap_capture.sweep(ctx, Panorama())
