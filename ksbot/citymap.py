"""City map: where the camera is, and where each building sits, in town pixels.

The town is bigger than one screen and is scrolled by hand, so fixed screen coordinates mean
nothing. This module builds a stitched panorama of the town and works out, from any single
frame, where on that panorama the camera is looking (translation only; the zoom is fixed).
Buildings are stored as positions on the panorama (buildings.yaml), so a mover can compute how
far to pan and then confirm it landed by locating the camera again.

Nothing here talks to the device. It is pure image and file code.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
import yaml

FRAME_W, FRAME_H = 720, 1280
# Parts of a city frame that are not town: HUD, bottom bar and chat, the side buttons and
# the right-hand event icons. Features are only taken from the rest.
OVERLAY_RECTS = (
    (0, 0, 720, 110),        # top HUD (animated timers, resources)
    (0, 1060, 720, 220),     # chat strip and bottom navigation
    (0, 200, 170, 140),      # left queue widget
    (0, 480, 50, 130),       # side-panel tab
    (590, 110, 130, 950),    # right-hand icon column
)
MIN_INLIERS = 12
BIN = 3  # px: vote bin for the translation estimate
TOLERANCE = 3.0  # px: a match within this of the winning shift is an inlier


def valid_mask(shape: tuple[int, int] | None = None) -> np.ndarray:
    """255 where the frame shows the town, 0 over the overlays."""
    h, w = shape or (FRAME_H, FRAME_W)
    mask = np.full((h, w), 255, np.uint8)
    for x, y, rw, rh in OVERLAY_RECTS:
        mask[y:y + rh, x:x + rw] = 0
    return mask


@dataclass(frozen=True)
class Location:
    x: float  # canvas position of the frame's top-left corner
    y: float
    inliers: int
    matches: int

    @property
    def confidence(self) -> float:
        return self.inliers / self.matches if self.matches else 0.0


_ORB = None


def _orb():
    global _ORB
    if _ORB is None:
        _ORB = cv2.ORB_create(nfeatures=3000, fastThreshold=10, edgeThreshold=15)
    return _ORB


def _gray(img: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img


def locate(canvas: np.ndarray, frame: np.ndarray, canvas_mask: np.ndarray | None = None
           ) -> Location | None:
    """Where the top-left of `frame` lies on `canvas`, or None if it cannot be placed.

    `canvas_mask` marks the canvas pixels that hold real town (255). Frame features come only
    from the town part of the frame. The estimate is the shift most matches agree on, so moving
    units, smoke and animated timers (which match nothing consistent) are ignored.
    """
    fm = valid_mask(frame.shape[:2])
    kp_f, de_f = _orb().detectAndCompute(_gray(frame), fm)
    kp_c, de_c = _orb().detectAndCompute(_gray(canvas), canvas_mask)
    if de_f is None or de_c is None or len(kp_f) < MIN_INLIERS or len(kp_c) < MIN_INLIERS:
        return None
    pairs = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(de_f, de_c, k=2)
    shifts = []
    for pair in pairs:
        if len(pair) < 2:
            continue
        a, b = pair
        if a.distance < 0.75 * b.distance:
            fx, fy = kp_f[a.queryIdx].pt
            cx, cy = kp_c[a.trainIdx].pt
            shifts.append((cx - fx, cy - fy))
    if len(shifts) < MIN_INLIERS:
        return None
    s = np.array(shifts, np.float64)
    bins = np.floor(s / BIN).astype(np.int64)
    keys, counts = np.unique(bins, axis=0, return_counts=True)
    votes = {tuple(k): c for k, c in zip(keys, counts)}
    scores = {}
    for (bx, by) in votes:  # a bin plus its neighbours, so a true shift on a bin edge is not split
        scores[(bx, by)] = sum(votes.get((bx + dx, by + dy), 0)
                               for dx in (-1, 0, 1) for dy in (-1, 0, 1))
    best = max(scores, key=scores.get)
    best_score = scores[best]
    # A second, different shift with nearly as many votes means a repeated pattern (walls, roads,
    # identical buildings): the placement is a guess, so refuse it.
    rival = max((v for k, v in scores.items() if max(abs(k[0] - best[0]), abs(k[1] - best[1])) > 3),
                default=0)
    if rival >= MIN_INLIERS and best_score < 2 * rival:
        return None
    centre = s[(np.abs(bins - np.array(best)) <= 1).all(axis=1)].mean(axis=0)
    inl = s[np.hypot(*(s - centre).T) <= TOLERANCE]
    if len(inl) < MIN_INLIERS:
        return None
    x, y = inl.mean(axis=0)
    return Location(float(x), float(y), int(len(inl)), int(len(s)))


class Panorama:
    """A growing canvas built from city frames. Each new frame is located against what is
    already there (so the camera path does not need to be known) and pasted in."""

    def __init__(self) -> None:
        self.canvas: np.ndarray | None = None
        self.mask: np.ndarray | None = None
        self.origin = (0, 0)  # canvas pixel of the first frame's top-left

    def add(self, frame: np.ndarray) -> Location | None:
        """Add one frame. Returns where it landed (relative to the first frame's top-left), or
        None if it could not be placed (nothing is pasted then)."""
        fmask = valid_mask(frame.shape[:2])
        if self.canvas is None:
            self.canvas = np.where(fmask[..., None] > 0, frame, 0).astype(np.uint8)
            self.mask = fmask.copy()
            return Location(0.0, 0.0, 0, 0)
        loc = locate(self.canvas, frame, self.mask)
        if loc is None:
            return None
        self._paste(frame, fmask, int(round(loc.x)), int(round(loc.y)))
        return Location(loc.x - self.origin[0], loc.y - self.origin[1], loc.inliers, loc.matches)

    def _paste(self, frame: np.ndarray, fmask: np.ndarray, x: int, y: int) -> None:
        h, w = frame.shape[:2]
        ch, cw = self.canvas.shape[:2]
        grow_l, grow_t = max(0, -x), max(0, -y)
        grow_r, grow_b = max(0, x + w - cw), max(0, y + h - ch)
        if grow_l or grow_t or grow_r or grow_b:
            self.canvas = cv2.copyMakeBorder(self.canvas, grow_t, grow_b, grow_l, grow_r,
                                             cv2.BORDER_CONSTANT, value=0)
            self.mask = cv2.copyMakeBorder(self.mask, grow_t, grow_b, grow_l, grow_r,
                                           cv2.BORDER_CONSTANT, value=0)
            self.origin = (self.origin[0] + grow_l, self.origin[1] + grow_t)
            x += grow_l
            y += grow_t
        region = (slice(y, y + h), slice(x, x + w))
        fresh = (fmask > 0) & (self.mask[region] == 0)  # only fill what is still unknown
        self.canvas[region][fresh] = frame[fresh]
        self.mask[region][fresh] = 255

    def save(self, directory: Path) -> None:
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(directory / "panorama.png"), self.canvas)
        cv2.imwrite(str(directory / "panorama_mask.png"), self.mask)

    @classmethod
    def load(cls, directory: Path) -> "Panorama":
        directory = Path(directory)
        pano = cls()
        pano.canvas = cv2.imread(str(directory / "panorama.png"), cv2.IMREAD_COLOR)
        pano.mask = cv2.imread(str(directory / "panorama_mask.png"), cv2.IMREAD_GRAYSCALE)
        if pano.canvas is None or pano.mask is None or pano.canvas.shape[:2] != pano.mask.shape:
            raise CityMapError(f"no usable panorama in {directory}")
        return pano

    def locate(self, frame: np.ndarray) -> Location | None:
        """Where the camera is on this panorama (frame top-left in canvas pixels). None if it
        cannot be placed, or if less than a fifth of the town part of the frame lands on mapped
        ground (a match out in the unknown is not a placement)."""
        loc = locate(self.canvas, frame, self.mask)
        if loc is None:
            return None
        fm = valid_mask(frame.shape[:2])
        x, y = int(round(loc.x)), int(round(loc.y))
        h, w = fm.shape
        ch, cw = self.mask.shape
        x0, y0, x1, y1 = max(x, 0), max(y, 0), min(x + w, cw), min(y + h, ch)
        if x1 <= x0 or y1 <= y0:
            return None
        known = ((self.mask[y0:y1, x0:x1] > 0) & (fm[y0 - y:y1 - y, x0 - x:x1 - x] > 0)).sum()
        return loc if known >= 0.2 * (fm > 0).sum() else None


# ---------------------------------------------------------------- building list
class CityMapError(ValueError):
    pass


CAMP_TROOPS = ("infantry", "cavalry", "archer")


@dataclass(frozen=True)
class MappedBuilding:
    name: str
    x: int  # centre of the building on the panorama
    y: int
    priority: int  # lower is tried first
    troop: str | None = None  # set for a troop camp


def load_buildings(path: Path, canvas_size: tuple[int, int] | None = None) -> list[MappedBuilding]:
    """Read buildings.yaml: a version and a list of buildings, each with name, x, y, priority.
    Unknown keys, duplicates, or positions off the panorama (when its size is given) are errors.
    Returned in the order they should be tried."""
    try:
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as e:
        raise CityMapError(f"cannot read {path}: {e}") from e
    if not isinstance(raw, dict) or set(raw) != {"version", "buildings"} or raw["version"] != 1:
        raise CityMapError("buildings file must be {version: 1, buildings: [...]}")
    if not isinstance(raw["buildings"], list):
        raise CityMapError("buildings must be a list")
    out, seen = [], set()
    for i, b in enumerate(raw["buildings"]):
        if not isinstance(b, dict) or not {"name", "x", "y", "priority"} <= set(b) \
                or set(b) - {"name", "x", "y", "priority", "troop"}:
            raise CityMapError(f"buildings[{i}]: needs name, x, y, priority (and optional troop)")
        name = b["name"]
        if not isinstance(name, str) or not name.strip():
            raise CityMapError(f"buildings[{i}]: name must be a non-empty string")
        if name in seen:
            raise CityMapError(f"duplicate building {name!r}")
        seen.add(name)
        for key in ("x", "y", "priority"):
            v = b[key]
            if isinstance(v, bool) or not isinstance(v, int) or v < 0 or (key == "priority" and v < 1):
                raise CityMapError(f"{name}: {key} must be a whole number >= {1 if key == 'priority' else 0}")
        troop = b.get("troop")
        if troop is not None and troop not in CAMP_TROOPS:
            raise CityMapError(f"{name}: troop must be one of {CAMP_TROOPS}")
        if canvas_size and not (b["x"] < canvas_size[0] and b["y"] < canvas_size[1]):
            raise CityMapError(f"{name}: position ({b['x']}, {b['y']}) is outside the panorama")
        out.append(MappedBuilding(name, b["x"], b["y"], b["priority"], troop))
    return sorted(out, key=lambda m: (m.priority, m.name))


def pan_needed(camera: Location, building: MappedBuilding, frame_size: tuple[int, int] = (FRAME_W, FRAME_H)
               ) -> tuple[int, int]:
    """How far the view must move so the building sits at the frame centre: (dx, dy) in town
    pixels. Positive dx means the view moves right (the finger drags left)."""
    cx = camera.x + frame_size[0] / 2
    cy = camera.y + frame_size[1] / 2
    return int(round(building.x - cx)), int(round(building.y - cy))
