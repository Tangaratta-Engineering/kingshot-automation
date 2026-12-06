"""Screen-to-screen navigation shared by the tasks.

Every tap goes through ctx.gate (the only tap path) with a Target found in the frame
that was just taken. Nothing here builds a Target itself, and nothing here ever asks for a
Finish / Stop / Buy target.

In dry-run the gate only "simulates" a tap, so the screen would not change. Continuing
would mean acting on a screen we did not really reach, hence DryRunStop: the flow stops at
the first simulated tap and reports what it would have done next.
"""
from __future__ import annotations

from ksbot import screens
from ksbot.model import Frame, Target
from ksbot.screens import Screen
from ksbot.tasks.base import Context

HUMAN_PAUSE = (0.8, 2.0)  # seconds between steps
POLL_SECONDS = (0.8, 1.2)
ENSURE_HOME_STEPS = 6
MAX_UNKNOWN_BACKS = 3
MAX_GOTO_STEPS = 8


class DryRunStop(Exception):
    """A simulated tap was made; the flow cannot continue without the screen changing."""


class NavigationError(Exception):
    """We are not where we expected to be, or the gate refused a tap."""


class GaveUp(NavigationError):
    """Recovery is pointless (unknown screen after 3 backs, disconnected). Do not retry."""


def screenshot_and_identify(ctx: Context) -> tuple[Frame, Screen]:
    frame = ctx.device.screenshot()
    return frame, screens.identify(frame)


def wait_for(ctx: Context, expected: set[Screen], timeout_s: float = 8.0,
             poll_s: float = 1.0) -> tuple[Frame, Screen]:
    """Poll until the same screen from `expected` is seen on two consecutive frames.

    Time is counted from the sleeps requested (not the wall clock), so tests with an
    injected ctx.sleep run instantly and deterministically.
    """
    elapsed = 0.0
    previous: Screen | None = None
    last: Screen | None = None
    while True:
        frame, screen = screenshot_and_identify(ctx)
        last = screen
        if screen == Screen.DISCONNECTED and screen not in expected:
            raise GaveUp("disconnected screen")
        if screen in expected and screen == previous:
            return frame, screen
        previous = screen if screen in expected else None
        if elapsed >= timeout_s:
            raise NavigationError(
                f"timed out waiting for {sorted(s.name for s in expected)}; last screen {last.name}")
        pause = poll_s * ctx.rng.uniform(*POLL_SECONDS)
        ctx.sleep(pause)
        elapsed += pause


def tap(ctx: Context, target: Target | None, reason: str) -> None:
    """Tap through the gate, then pause like a person. Raises instead of returning a status."""
    if target is None:
        raise NavigationError(f"nothing to tap for: {reason}")
    if ctx.gate is None:
        raise NavigationError("no tap gate (observe-only?)")
    outcome = ctx.gate.tap(target, reason=reason)
    if outcome.refused:
        raise NavigationError(f"tap {target.name!r} refused: {outcome.refused}")
    if outcome.simulated:
        raise DryRunStop(f"dry-run: would tap {target.name} ({reason}) next; stopping flow here")
    ctx.sleep(ctx.rng.uniform(*HUMAN_PAUSE))


def hold(ctx: Context, target: Target | None, seconds: float, reason: str) -> None:
    """The bounded long press of the furniture Upgrade through the gate (which refuses it for any
    other target or screen). The press itself blocks for `seconds`."""
    if target is None:
        raise NavigationError(f"nothing to hold for: {reason}")
    if ctx.gate is None:
        raise NavigationError("no tap gate (observe-only?)")
    outcome = ctx.gate.hold(target, seconds, reason=reason)
    if outcome.refused:
        raise NavigationError(f"hold {target.name!r} refused: {outcome.refused}")
    if outcome.simulated:
        raise DryRunStop(f"dry-run: would hold {target.name} ({reason}) next; stopping flow here")
    ctx.sleep(ctx.rng.uniform(*HUMAN_PAUSE))


def swipe(ctx: Context, reason: str) -> None:
    """The bounded tech-tree drag through the gate (which refuses it anywhere but TECH_TREE)."""
    if ctx.gate is None:
        raise NavigationError("no tap gate (observe-only?)")
    outcome = ctx.gate.swipe(reason=reason)
    if outcome.refused:
        raise NavigationError(f"swipe refused: {outcome.refused}")
    if outcome.simulated:
        raise DryRunStop(f"dry-run: would swipe ({reason}) next; stopping flow here")
    ctx.sleep(ctx.rng.uniform(*HUMAN_PAUSE))


def pan(ctx: Context, dx: int, dy: int, reason: str) -> None:
    """One bounded city drag through the gate (refused anywhere but the plain city)."""
    if ctx.gate is None:
        raise NavigationError("no tap gate (observe-only?)")
    outcome = ctx.gate.pan(dx, dy, reason=reason)
    if outcome.refused:
        raise NavigationError(f"pan refused: {outcome.refused}")
    if outcome.simulated:
        raise DryRunStop(f"dry-run: would pan ({dx}, {dy}) ({reason}) next; stopping flow here")
    ctx.sleep(ctx.rng.uniform(*HUMAN_PAUSE) + 0.6)  # let the drag settle before looking again


def pan_to(ctx: Context, panorama, building, *, tolerance: int = 45, max_steps: int = 8):
    """Move the town view until `building` is near the screen centre. Each step locates the
    camera on the panorama, drags toward the target, and learns, per axis, how far the view
    really moved per commanded pixel. An axis that stops moving despite a long drag has hit the
    edge of the town: that is accepted only if the building is then visible on screen. Returns
    the final Location. Raises NavigationError if the camera cannot be located (lost), the view
    stops with the building still hidden, or it does not converge within max_steps."""
    from ksbot import citymap
    from ksbot import regions as R

    gain = [1.0, 1.0]  # actual movement per commanded pixel, learned as we go
    stalled = [False, False]
    prev, last_cmd = None, None
    for step in range(max_steps + 1):
        frame = ctx.device.screenshot()
        loc = panorama.locate(frame.image)
        if loc is None:
            raise NavigationError("lost: cannot place the camera on the city map")
        if prev is not None and last_cmd is not None:
            moved = (loc.x - prev.x, loc.y - prev.y)
            for i in (0, 1):
                if abs(last_cmd[i]) >= 100:  # learn only from a long enough drag
                    if abs(moved[i]) < 6:
                        stalled[i] = True
                    else:
                        stalled[i] = False
                        gain[i] = max(0.3, min(1.5, 0.5 * gain[i] + 0.5 * (moved[i] / last_cmd[i])))
        need = citymap.pan_needed(loc, building)
        open_axes = [i for i in (0, 1) if abs(need[i]) > tolerance and not stalled[i]]
        if not open_axes:
            if any(stalled) and any(abs(need[i]) > tolerance for i in (0, 1)):
                bx, by = int(building.x - loc.x), int(building.y - loc.y)
                if not (0 <= by < citymap.FRAME_H and 0 <= bx < citymap.FRAME_W
                        and citymap.valid_mask()[by, bx] > 0):
                    raise NavigationError(f"city view stopped before {building.name} came on screen")
            return loc
        if step == max_steps:
            break
        cmd = tuple(int(max(-R.CITY_PAN_MAX, min(R.CITY_PAN_MAX, round(need[i] / gain[i]))))
                    if i in open_axes else 0 for i in (0, 1))
        if max(abs(c) for c in cmd) < R.CITY_PAN_MIN:  # a drag shorter than this could read as a tap
            i = max(open_axes, key=lambda a: abs(need[a]))
            cmd = tuple((R.CITY_PAN_MIN if need[i] > 0 else -R.CITY_PAN_MIN) if a == i else cmd[a]
                        for a in (0, 1))
        prev, last_cmd = loc, cmd
        pan(ctx, cmd[0], cmd[1], f"toward {building.name}")
    raise NavigationError(f"city view did not reach {building.name} in {max_steps} drags")


def back(ctx: Context, reason: str) -> None:
    if ctx.gate is None:
        raise NavigationError("no tap gate (observe-only?)")
    outcome = ctx.gate.back(reason=reason)
    if outcome.refused:
        raise NavigationError(f"back refused: {outcome.refused}")
    if outcome.simulated:
        raise DryRunStop(f"dry-run: would press BACK ({reason}) next; stopping flow here")
    ctx.sleep(ctx.rng.uniform(*HUMAN_PAUSE))


def ensure_home(ctx: Context) -> Frame:
    """Close whatever is open until the plain home screen shows; return that frame."""
    unknown_backs = 0
    for _ in range(ENSURE_HOME_STEPS):
        frame, screen = screenshot_and_identify(ctx)
        if screen == Screen.HOME:
            return frame
        if screen == Screen.HOME_PANEL_OPEN:
            tap(ctx, screens.find_panel_close_tab(frame), "close growth panel")
        elif screen in (Screen.UPGRADE, Screen.GET_MORE, Screen.AUTO_JOIN):
            close_x = screens.find_dialog_close_x(frame)
            if close_x is not None:
                tap(ctx, close_x, f"close {screen.name} dialog")
            else:  # bottom-sheet layout (no X): Android BACK, bounded like UNKNOWN
                if unknown_backs >= MAX_UNKNOWN_BACKS:
                    raise GaveUp(f"{screen.name} screen will not close, stopping")
                unknown_backs += 1
                back(ctx, f"close {screen.name} sheet")
        elif screen in (Screen.WAR, Screen.ALLIANCE):
            tap(ctx, screens.find_back_arrow(frame), f"back out of {screen.name}")
        elif screen == Screen.DISCONNECTED:
            raise GaveUp("disconnected screen")
        elif screen == Screen.WORLD_MAP:  # never BACK on the map (may open an exit dialog)
            tap(ctx, screens.find_world_town_button(frame), "return from world map to city")
        elif screen in (Screen.BUILDING_INFO, Screen.BUILDING_MENU):
            # no close button: Android BACK, bounded like UNKNOWN
            if unknown_backs >= MAX_UNKNOWN_BACKS:
                raise GaveUp(f"{screen.name} will not close, stopping")
            unknown_backs += 1
            back(ctx, f"close {screen.name}")
        elif screen == Screen.TECH_NODE_POPUP:
            close_x = screens.find_dialog_close_x(frame)  # never Finish / Research
            if close_x is not None:
                tap(ctx, close_x, "close tech node popup")
            else:
                if unknown_backs >= MAX_UNKNOWN_BACKS:
                    raise GaveUp("tech node popup will not close, stopping")
                unknown_backs += 1
                back(ctx, "close tech node popup")
        elif screen in (Screen.TRAINING, Screen.TRAINING_IN_PROGRESS, Screen.TECH_TREE):
            arrow = screens.find_back_arrow(frame)
            done = False
            if arrow is not None:
                try:
                    tap(ctx, arrow, f"back out of {screen.name}")
                    done = True
                except DryRunStop:
                    raise
                except NavigationError:  # e.g. the gem guard trips on this screen's blue background
                    pass
            if not done:
                if unknown_backs >= MAX_UNKNOWN_BACKS:
                    raise GaveUp(f"{screen.name} will not close, stopping")
                unknown_backs += 1
                back(ctx, f"back out of {screen.name}")
        else:  # UNKNOWN
            if unknown_backs >= MAX_UNKNOWN_BACKS:
                raise GaveUp("unknown screen, stopping")
            unknown_backs += 1
            back(ctx, "unknown screen")
    raise NavigationError(f"ensure_home: not home after {ENSURE_HOME_STEPS} steps")


def _queue_visible(frame: Frame) -> bool:
    return bool(screens.parse_building_queue(frame))


def open_building_panel(ctx: Context) -> Frame:
    """Open the growth panel on the Town tab; return the frame showing the Building Queue.

    A panel that is already open is used without tapping. If the Building Queue section is
    still missing after the Town tab was tried, the frame is returned anyway and the caller
    sees zero rows.
    """
    frame, screen = screenshot_and_identify(ctx)
    if screen not in (Screen.HOME, Screen.HOME_PANEL_OPEN):
        frame = ensure_home(ctx)
        screen = Screen.HOME
    if screen == Screen.HOME:
        tap(ctx, screens.find_panel_open_tab(frame), "open growth panel")
        try:
            frame, _ = wait_for(ctx, {Screen.HOME_PANEL_OPEN})
        except GaveUp:
            raise
        except NavigationError:  # the tap may have hit a look-alike tab on another screen
            frame = ensure_home(ctx)
            tap(ctx, screens.find_panel_open_tab(frame), "open growth panel (retry)")
            frame, _ = wait_for(ctx, {Screen.HOME_PANEL_OPEN})
    if not _queue_visible(frame):
        town = screens.find_town_tab(frame)
        if town is not None:
            tap(ctx, town, "show Town tab (Building Queue)")
            frame, _ = wait_for(ctx, {Screen.HOME_PANEL_OPEN})
    return frame


def goto_war(ctx: Context) -> tuple[Frame, Screen]:
    """HOME -> Alliance -> War (Rally tab, where the Auto-Join button is).

    Returns (frame, WAR) with the Auto-Join button visible in either state, or
    (frame, AUTO_JOIN) when the dialog is already open. Never taps the button.
    """
    tried_rally_tab = False
    for _ in range(MAX_GOTO_STEPS):
        frame, screen = screenshot_and_identify(ctx)
        if screen == Screen.AUTO_JOIN:
            return frame, screen
        if screen == Screen.HOME:
            tap(ctx, screens.find_nav_alliance(frame), "open Alliance")
            wait_for(ctx, {Screen.ALLIANCE})
        elif screen == Screen.ALLIANCE:
            tap(ctx, screens.find_war_tile(frame), "open War")
            wait_for(ctx, {Screen.WAR})
        elif screen == Screen.WAR:
            if screens.find_auto_join_button(frame) is not None:
                return frame, screen
            if tried_rally_tab:
                raise NavigationError("Auto-Join button not found on the War screen")
            tried_rally_tab = True
            tap(ctx, screens.find_rally_tab(frame), "show Rally tab")
            wait_for(ctx, {Screen.WAR})
        else:
            ensure_home(ctx)
    raise NavigationError(f"goto_war: not there after {MAX_GOTO_STEPS} steps")


def open_auto_join_dialog(ctx: Context, war_frame: Frame) -> Frame:
    """Tap the War screen's Auto-Join / Auto-joining button (just detected in `war_frame`)
    and wait for the dialog. Only opens the dialog: Stop is never involved."""
    tap(ctx, screens.find_auto_join_button(war_frame), "open Auto-Join dialog")
    frame, _ = wait_for(ctx, {Screen.AUTO_JOIN})
    return frame


def goto_auto_join(ctx: Context) -> Frame:
    """HOME -> Alliance -> War (-> Rally tab) -> Auto-Join button -> Auto-Join dialog."""
    frame, screen = goto_war(ctx)
    if screen == Screen.AUTO_JOIN:
        return frame
    return open_auto_join_dialog(ctx, frame)
