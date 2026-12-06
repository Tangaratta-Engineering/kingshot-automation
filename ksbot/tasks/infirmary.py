"""Heal injured troops at the Infirmary.

`heal_from_menu` is the whole in-game flow once the camera is on the Infirmary and its floating
menu is open: tap the third (Heal) hex, read the "Heal Injured" screen, tap its teal Heal button.
Finding the Infirmary (panning the town to it and opening its menu) belongs to the city map and is
not part of this module. Only the Heal hex and the Heal button are tapped here: Finish, Quick
Select and Speedups never are, and a shortfall is never bought or replenished.
"""
from __future__ import annotations

import logging

from ksbot import navigation, screens
from ksbot.navigation import NavigationError
from ksbot.screens import Screen
from ksbot.tasks.base import Context

log = logging.getLogger("ksbot.infirmary")

HEAL_BUTTON = "Heal"
HEAL_HEX = "menu_heal_hex"


class NothingToHeal(Exception):
    """The Heal screen shows no injured troops (a normal outcome, not a failure)."""


def heal_from_menu(ctx: Context, frame) -> int:
    """Heal everything the game offers. Returns the number of troops healed. Raises
    NothingToHeal when there are none, NavigationError for anything unexpected (the caller backs
    out with navigation.ensure_home)."""
    hexagon = screens.parse_heal_hex(frame)
    if hexagon is None or hexagon.name != HEAL_HEX:
        raise NavigationError("infirmary menu without a usable Heal hex")
    navigation.tap(ctx, hexagon, "Heal hex on the Infirmary menu")
    frame, screen = navigation.wait_for(ctx, {Screen.HEAL, Screen.HOME, Screen.BUILDING_MENU})
    if screen != Screen.HEAL:
        raise NavigationError(f"expected the Heal Injured screen, saw {screen.name}")
    info = screens.parse_heal_screen(frame)
    if info is None:
        raise NavigationError("heal screen not parsed")
    if not info.injured:
        raise NothingToHeal()
    if info.shortfall:
        raise NavigationError("heal resource shortfall (not buying or replenishing)")
    if not info.costs:
        raise NavigationError("no heal costs read (unreadable is unsafe)")
    if info.heal_button is None or info.heal_button.name != HEAL_BUTTON:
        raise NavigationError("no usable Heal button")
    log.info("healing %s injured troops, takes %s", info.injured, info.duration)
    navigation.tap(ctx, info.heal_button, "Heal")
    frame, screen = navigation.wait_for(ctx, {Screen.HOME, Screen.BUILDING_MENU, Screen.HEAL})
    if screen == Screen.HEAL:
        again = screens.parse_heal_screen(frame)
        if again is not None and again.injured:
            raise NavigationError("Heal was tapped but the injured count did not change")
    return int(info.injured)
