import numpy as np
import cv2
import pytest
import yaml

from ksbot import citymap
from ksbot.citymap import (CityMapError, Location, MappedBuilding, Panorama, load_buildings,
                           locate, pan_needed, valid_mask)

RNG = np.random.default_rng(3)


def make_town(w=2000, h=2600):
    """A synthetic 'town': grass noise plus many distinct shapes, so features are plentiful."""
    img = (RNG.normal(110, 18, (h, w, 3))).clip(0, 255).astype(np.uint8)
    img = cv2.GaussianBlur(img, (0, 0), 2)
    for _ in range(900):
        x, y = int(RNG.integers(0, w)), int(RNG.integers(0, h))
        col = tuple(int(c) for c in RNG.integers(0, 255, 3))
        if RNG.random() < 0.5:
            cv2.rectangle(img, (x, y), (x + int(RNG.integers(15, 60)), y + int(RNG.integers(15, 60))), col, -1)
        else:
            cv2.circle(img, (x, y), int(RNG.integers(8, 30)), col, -1)
        cv2.line(img, (x, y), (x + int(RNG.integers(-50, 50)), y + int(RNG.integers(-50, 50))), col, 2)
    return img


TOWN = make_town()


def frame_at(x, y, animate=True):
    """What the screen shows with the camera at (x, y): the town plus fixed overlays and some
    moving clutter."""
    f = TOWN[y:y + 1280, x:x + 720].copy()
    cv2.rectangle(f, (0, 0), (720, 100), (30, 30, 30), -1)          # HUD
    cv2.putText(f, "02:40  32/32  17.0M", (30, 60), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (255, 255, 255), 3)
    cv2.rectangle(f, (0, 1170), (720, 1280), (60, 90, 120), -1)      # bottom nav
    cv2.rectangle(f, (600, 300), (700, 700), (200, 50, 50), -1)       # right icons
    if animate:
        for _ in range(8):  # smoke / units that differ every frame
            cv2.circle(f, (int(RNG.integers(100, 560)), int(RNG.integers(150, 1000))),
                       int(RNG.integers(6, 14)), tuple(int(c) for c in RNG.integers(0, 255, 3)), -1)
    return f


@pytest.mark.parametrize("pos", [(0, 0), (300, 400), (1100, 1200), (555, 777)])
def test_locate_recovers_camera_position(pos):
    pano = Panorama()
    pano.canvas = TOWN.copy()
    pano.mask = np.full(TOWN.shape[:2], 255, np.uint8)
    loc = pano.locate(frame_at(*pos))
    assert loc is not None
    assert abs(loc.x - pos[0]) <= 1.5 and abs(loc.y - pos[1]) <= 1.5
    assert loc.inliers >= citymap.MIN_INLIERS


def test_locate_refuses_an_unrelated_frame():
    other = (RNG.normal(60, 70, (1280, 720, 3))).clip(0, 255).astype(np.uint8)
    assert locate(TOWN, other) is None


def test_stitching_a_sweep_matches_the_town():
    pano = Panorama()
    path = [(400, 500), (400, 1000), (850, 1000), (850, 500)]  # overlapping steps
    first = pano.add(frame_at(*path[0]))
    assert first.inliers == 0
    placed = [pano.add(frame_at(*p)) for p in path[1:]]
    assert all(p is not None for p in placed)
    for (px, py), loc in zip(path[1:], placed):  # positions relative to the first frame
        assert abs(loc.x - (px - path[0][0])) <= 1.5
        assert abs(loc.y - (py - path[0][1])) <= 1.5
    assert pano.canvas.shape[1] >= 720 + 450 and pano.canvas.shape[0] >= 1280 + 500
    # the stitched canvas knows where a fresh frame is, relative to the same origin
    probe = pano.locate(frame_at(600, 800))
    assert probe is not None
    assert abs((probe.x - pano.origin[0]) - (600 - path[0][0])) <= 1.5


def test_frame_that_does_not_overlap_is_not_pasted():
    pano = Panorama()
    pano.add(frame_at(0, 0))
    before = pano.canvas.shape
    assert pano.add(frame_at(1250, 1300)) is None
    assert pano.canvas.shape == before


def test_save_and_load_round_trip(tmp_path):
    pano = Panorama()
    pano.add(frame_at(100, 100))
    pano.add(frame_at(100, 600))
    pano.save(tmp_path)
    again = Panorama.load(tmp_path)
    assert again.canvas.shape == pano.canvas.shape
    assert again.locate(frame_at(100, 350)) is not None
    with pytest.raises(CityMapError):
        Panorama.load(tmp_path / "missing")


def test_valid_mask_hides_the_overlays():
    m = valid_mask()
    assert m[50, 300] == 0 and m[1200, 300] == 0 and m[600, 650] == 0
    assert m[600, 300] == 255


# ---------------------------------------------------------------- buildings file
def _write(tmp_path, data):
    p = tmp_path / "b.yaml"
    p.write_text(yaml.safe_dump(data), encoding="utf-8")
    return p


GOOD = {"version": 1, "buildings": [
    {"name": "Barracks", "x": 900, "y": 800, "priority": 5, "troop": "infantry"},
    {"name": "Town Center", "x": 500, "y": 400, "priority": 1},
]}


def test_buildings_load_in_priority_order(tmp_path):
    out = load_buildings(_write(tmp_path, GOOD), canvas_size=(2000, 2000))
    assert [b.name for b in out] == ["Town Center", "Barracks"]
    assert out[1].troop == "infantry"


@pytest.mark.parametrize("mutate", [
    lambda d: d["buildings"].append({"name": "Barracks", "x": 1, "y": 1, "priority": 9}),
    lambda d: d["buildings"][0].update(priority=0),
    lambda d: d["buildings"][0].update(x=-3),
    lambda d: d["buildings"][0].update(x=True),
    lambda d: d["buildings"][0].update(troop="navy"),
    lambda d: d["buildings"][0].update(extra=1),
    lambda d: d["buildings"][0].update(x=5000),
    lambda d: d.update(version=2),
    lambda d: d["buildings"][0].pop("y"),
])
def test_bad_buildings_files_are_refused(tmp_path, mutate):
    import copy
    data = copy.deepcopy(GOOD)
    mutate(data)
    with pytest.raises(CityMapError):
        load_buildings(_write(tmp_path, data), canvas_size=(2000, 2000))


def test_missing_buildings_file(tmp_path):
    with pytest.raises(CityMapError):
        load_buildings(tmp_path / "nope.yaml")


def test_pan_needed_centres_the_building():
    cam = Location(100, 200, 50, 60)
    b = MappedBuilding("Barracks", 800, 1000, 1)
    dx, dy = pan_needed(cam, b)
    assert (dx, dy) == (800 - (100 + 360), 1000 - (200 + 640))
    assert pan_needed(Location(440, 360, 1, 1), b) == (0, 0)
