"""Build the city panorama by sweeping the view over the whole town.

Walks to the top-left corner of the town, then covers it in rows, stitching every frame into a
Panorama. The edge of the town is found by the view refusing to move. Only city drags through
the gate (navigation.pan) are used, so the usual safety rules apply: plain city screen only,
bounded distance, tap and swipe budgets, STOP file.
"""
from __future__ import annotations

import math

from ksbot import navigation, regions as R, screens
from ksbot.citymap import Panorama
from ksbot.navigation import NavigationError
from ksbot.tasks.base import Context

EDGE_FRACTION = 0.3  # moved less than this share of the expected shift = the edge of the town


def sweep(ctx: Context, pano: Panorama, *, step: int = 300, max_frames: int = 200) -> int:
    """Cover the town. Returns the number of frames stitched. Raises NavigationError if the
    camera is lost (a frame cannot be placed) or the frame cap is hit before the town is covered."""
    if not 100 <= step <= R.CITY_PAN_MAX:
        raise NavigationError(f"step must be 100..{R.CITY_PAN_MAX}, got {step}")
    frames = 0
    pos = None

    def take():
        nonlocal frames, pos
        frame = ctx.device.screenshot()
        screen = screens.identify(frame)
        if screen != screens.Screen.HOME:
            raise NavigationError(f"the sweep needs the plain city; the screen is {screen.name}")
        loc = pano.add(frame.image)
        if loc is None:
            raise NavigationError("lost: a frame did not overlap the panorama; stopping the sweep")
        frames += 1
        if frames > max_frames:
            raise NavigationError(f"frame cap {max_frames} reached before the town was covered")
        pos = (loc.x, loc.y)
        return pos

    def move(dx: int, dy: int, why: str) -> bool:
        """Pan and stitch; True if the view really moved (False = the edge of the town)."""
        before = pos
        navigation.pan(ctx, dx, dy, why)
        after = take()
        shift = math.hypot(after[0] - before[0], after[1] - before[1])
        return shift >= EDGE_FRACTION * math.hypot(dx, dy) * 0.85  # 0.85: a drag rarely moves the full distance

    take()
    while move(-step, 0, "sweep: to the left edge"):
        pass
    while move(0, -step, "sweep: to the top edge"):
        pass
    direction = 1
    while True:
        while move(direction * step, 0, "sweep: along the row"):
            pass
        if not move(0, step, "sweep: next row"):
            break
        direction = -direction
    return frames
