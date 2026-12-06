"""Construction task: keep every building queue busy.

Flow per cycle: open the growth panel, read the Building Queue rows (recording each busy
row's end time), and for each idle row tap its arrow (the game's recommended building).
The game then shows a building info sheet at the bottom of the screen: tap its header
Upgrade to open the Upgrade requirements screen, tap Upgrade there, and on a resource
shortfall use "Replenish All" once and retry Upgrade once.

Only Upgrade and Replenish All are ever tapped (plus navigation). Finish/Stop/Buy targets
are never produced by the parsers and would be refused by the gate. The per-item "Use"
button is deliberately not used: Replenish All is the button the user chose, and Use would
need quantity logic (which item, how many) that an OCR slip could turn into a waste of
backpack items.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta

from ksbot import navigation, screens
from ksbot.model import Frame
from ksbot.navigation import DryRunStop, NavigationError
from ksbot.screens import QueueRow, Screen
from ksbot.state import State
from ksbot.tasks.base import Context, TaskResult

log = logging.getLogger("ksbot.construction")

AFTER_ARROW = {Screen.UPGRADE, Screen.GET_MORE, Screen.BUILDING_INFO, Screen.BUILDING_MENU,
               Screen.HOME,
               Screen.HOME_PANEL_OPEN, Screen.UNKNOWN}
AFTER_MENU_UPGRADE = {Screen.UPGRADE, Screen.GET_MORE, Screen.BUILDING_INFO, Screen.BUILDING_MENU,
                      Screen.HOME, Screen.HOME_PANEL_OPEN, Screen.UNKNOWN}
AFTER_DISMISS = {Screen.UPGRADE, Screen.BUILDING_INFO, Screen.GET_MORE, Screen.BUILDING_MENU,
                 Screen.HOME, Screen.HOME_PANEL_OPEN, Screen.UNKNOWN}
AFTER_INFO_UPGRADE = {Screen.UPGRADE, Screen.GET_MORE, Screen.BUILDING_INFO, Screen.HOME,
                      Screen.HOME_PANEL_OPEN, Screen.UNKNOWN}
AFTER_UPGRADE = {Screen.GET_MORE, Screen.UPGRADE, Screen.HOME, Screen.HOME_PANEL_OPEN, Screen.UNKNOWN}
AFTER_REPLENISH = {Screen.GET_MORE, Screen.UPGRADE, Screen.UNKNOWN}
GRACE_SECONDS = 3.0
ALLOWED_BUTTONS = frozenset({"Upgrade", "Replenish All"})
# targets that belong to other tasks (Research / tech tree, troop collection, reconnect)
CAMP_TROOP = {"barracks": "infantry", "stable": "cavalry", "archeryrange": "archer",
              "range": "archer"}
FURNITURE_HOLD_SECONDS = 5.0  # one long press on the furniture Upgrade (the gate caps it at 8 s)
FURNITURE_RECHECK_SECONDS = 30  # re-check this soon after a run that made house progress
FURNITURE_MAX_STALLS = 2  # stop after this many consecutive actions that did not raise the %
FURNITURE_FRAME = {Screen.UNKNOWN, Screen.HOME, Screen.HOME_PANEL_OPEN, Screen.BUILDING_INFO,
                   Screen.GET_MORE, Screen.UPGRADE}
FORBIDDEN_NAV = frozenset({"menu_research_hex", "tech_node", "research_help", "tech_growth_tab",
                           "tech_economy_tab", "tech_battle_tab",
                           "reconnect_button"})


class ConstructionTask:
    name = "construction"

    def __init__(self, config) -> None:
        self.config = config
        self._dismissed: set = set()
        self._furniture_actions = 0  # furniture holds + fallback taps in this run
        self._prev_wanted: dict = {}  # camp_wanted as it stood when this run began

    # ------------------------------------------------------------ scheduling
    def next_due(self, state: State, now: datetime) -> datetime | None:
        return self._due(state, state.task(self.name).last_run, now)

    def _due(self, state: State, last_run: datetime | None, now: datetime) -> datetime | None:
        if last_run is None:
            # never ran: look at the panel now. Recorded end times (e.g. from an observe-only
            # run) say nothing about idle slots, so they must not postpone the first look.
            return now
        candidates = list(state.queue_end.values())
        if state.furniture_recheck is not None:
            candidates.append(state.furniture_recheck)  # soon after a furniture Upgrade, once
        for troop in state.camps_held(now):  # a wanted camp frees up when its training ends
            end = state.training_end.get(troop)
            if end is not None and end > now:  # a past end time would wake us every cycle
                candidates.append(end)
        if state.queue_idle:
            # idle but unfillable: retry on the slow fallback, never hammer it
            if last_run is None:
                candidates.append(now)
            else:
                fallback = timedelta(minutes=self.config.scheduling.fallback_recheck_minutes)
                candidates.append(last_run + fallback)
        return min(candidates) if candidates else None

    # ------------------------------------------------------------ run
    def run(self, ctx: Context) -> TaskResult:
        progress = _Progress()
        self._furniture_actions = 0
        ctx.state.furniture_recheck = None  # re-set only by a furniture tap in this run
        try:
            return self._run(ctx, progress)
        except DryRunStop as e:
            return TaskResult("dry_run_stopped", None, str(e))
        except NavigationError as e:
            ctx.log.warning("construction aborted: %s", e)
            if progress.idle:
                ctx.state.queue_idle = list(progress.idle)  # retry on the fallback schedule
            self._save_shot(ctx, "construction-aborted")
            if not isinstance(e, navigation.GaveUp):
                try:
                    navigation.ensure_home(ctx)
                except (NavigationError, DryRunStop) as e2:
                    ctx.log.warning("construction: could not get back home: %s", e2)
            return TaskResult("aborted", None, f"{e}; {progress.notes()}".strip("; "))

    def _run(self, ctx: Context, progress: "_Progress") -> TaskResult:
        _, rows = self._read_panel(ctx)
        if not rows:
            self._save_shot(ctx, "construction-no-rows")
            self._close(ctx)
            return TaskResult("failed", None, "no Building Queue rows read (screenshot saved)")

        # Remember which queues are idle BEFORE trying anything: if the run aborts part-way, the
        # idle slots must still make construction due again on the fallback schedule (not only
        # when some other queue's build ends).
        progress.idle = [str(r.index) for r in rows if r.state == "idle"]
        ctx.state.queue_idle = list(progress.idle)
        # Re-noted below only if a camp is still what blocks a slot. The first-seen time is kept
        # so the 12 h expiry counts from when the camp was first wanted, not the latest run.
        self._prev_wanted = dict(ctx.state.camp_wanted)
        ctx.state.camp_wanted.clear()
        attempted: set[int] = set()
        while True:
            row = next((r for r in rows if r.state == "idle" and r.index not in attempted), None)
            if row is None:
                break
            attempted.add(row.index)
            started = self._fill_slot(ctx, row)
            # Re-open the panel: it confirms the row is now busy and its timer wins over
            # the duration read from the Upgrade button.
            frame, rows = self._read_panel(ctx)
            now_row = rows[row.index] if row.index < len(rows) else None
            if now_row is not None and now_row.state == "busy":
                progress.filled.append(row.index)
            else:
                if started:
                    ctx.log.warning("slot %d: Upgrade was tapped but the panel does not show it "
                                    "busy", row.index)
                progress.unfilled.append(row.index)

        still_idle = [str(r.index) for r in rows if r.state == "idle"]
        ctx.state.queue_idle = still_idle or [str(i) for i in progress.unfilled if not rows]
        self._close(ctx)
        done = ctx.now()
        status = "ok" if not progress.unfilled and not still_idle else "skipped"
        return TaskResult(status, self._due(ctx.state, done, done), progress.notes())

    # ------------------------------------------------------------ panel
    def _read_panel(self, ctx: Context) -> tuple[Frame, list[QueueRow]]:
        frame = navigation.open_building_panel(ctx)
        rows = screens.parse_building_queue(frame)
        self._record(ctx, rows)
        return frame, rows

    def _record(self, ctx: Context, rows: list[QueueRow]) -> None:
        st, now = ctx.state, ctx.now()
        for row in rows:
            idx = str(row.index)
            if row.state == "busy":
                if row.remaining is not None:
                    st.queue_end[idx] = now + row.remaining
                    ctx.log.info("queue %s busy, ends %s", idx, st.queue_end[idx].strftime("%H:%M:%S"))
                else:
                    ctx.log.info("queue %s busy, timer not read", idx)
            elif row.state == "idle":
                st.queue_end.pop(idx, None)
                if row.idle_window is not None:
                    st.queue_idle_expiry = now + row.idle_window
                ctx.log.info("queue %s idle (%s)", idx, row.label)
            else:
                ctx.log.info("queue %s in an unknown state (%s); not touching it", idx, row.label)

    def _close(self, ctx: Context) -> None:
        try:
            navigation.ensure_home(ctx)
        except DryRunStop as e:
            ctx.log.info("%s", e)  # reading finished; only the closing tap was simulated

    # ------------------------------------------------------------ one slot
    def _fill_slot(self, ctx: Context, row: QueueRow) -> bool:
        attempts = max(1, self.config.tasks.construction.max_attempts_per_slot)
        building_tapped = False  # the building at the camera is tapped at most once per slot
        for attempt in range(1, attempts + 1):
            self._dismissed = set()  # one hand-dismissal tap per screen per attempt
            if row.arrow is None:
                ctx.log.warning("slot %d: no arrow found; skipping", row.index)
                return False
            self._tap(ctx, row.arrow, f"queue arrow, row {row.index}")
            frame, screen = self._resolve(ctx, AFTER_ARROW, {Screen.UPGRADE, Screen.GET_MORE,
                                                             Screen.BUILDING_INFO,
                                                             Screen.BUILDING_MENU})
            if screen == Screen.HOME and not building_tapped:
                # camera moved to the building but no sheet/menu: a finished-training bubble may
                # float above it; tapping the building once collects it (and may open the menu)
                frame, screen = navigation.screenshot_and_identify(ctx)  # fresh frame for the gate
                target = (screens.parse_building_at_camera(frame, after_tap=True)
                          if screen == Screen.HOME else None)
                if target is not None:
                    building_tapped = True
                    ctx.log.info("slot %d: city view after the arrow; tapping the building once",
                                 row.index)
                    self._tap(ctx, target, f"tap the building at the camera, slot {row.index}")
                    frame, screen = self._resolve(ctx, AFTER_ARROW, {
                        Screen.UPGRADE, Screen.GET_MORE, Screen.BUILDING_INFO, Screen.BUILDING_MENU})
            if screen == Screen.UNKNOWN:
                frame, screen2 = navigation.screenshot_and_identify(ctx)  # fresh frame for the gate
                target = screens.parse_furniture_upgrade(frame) if screen2 == Screen.UNKNOWN else None
                if target is not None:
                    started, frame, screen = self._furniture_upgrade(ctx, row.index, frame, target)
                    if screen != Screen.BUILDING_INFO:
                        return started
                    # a teal header Upgrade appeared (house complete): the normal path takes over
            if screen == Screen.BUILDING_MENU:  # floating Details / Upgrade / <third> hex menu
                frame, screen = self._open_upgrade_from_menu(ctx, row.index, frame)
                if screen is None:
                    return False
            if screen == Screen.BUILDING_INFO:
                frame, screen = self._open_upgrade_from_sheet(ctx, row.index, frame)
                if screen is None:
                    return False
            if screen == Screen.UPGRADE:
                return self._upgrade(ctx, row.index, frame)
            if screen == Screen.GET_MORE:  # the sheet's Upgrade led straight to a shortfall
                return self._shortfall_first(ctx, row.index, frame)
            ctx.log.warning("slot %d: recommended building not upgradable or blocked "
                            "(screen after arrow: %s)", row.index, screen.name)
            self._save_shot(ctx, f"construction-slot{row.index}-{screen.name.lower()}")
            if screen in (Screen.HOME, Screen.HOME_PANEL_OPEN) and attempt < attempts:
                _, rows = self._read_panel(ctx)
                again = rows[row.index] if row.index < len(rows) else None
                if again is None or again.state != "idle":
                    return again is not None and again.state == "busy"
                row = again
                continue
            navigation.ensure_home(ctx)
            return False
        return False

    def _furniture_room(self, ctx: Context) -> str | None:
        """Why no further furniture action may be made (a cap), or None."""
        cfg = self.config.tasks.construction
        if self._furniture_actions >= cfg.max_furniture_holds_per_run:
            return f"furniture cap for this run reached ({cfg.max_furniture_holds_per_run})"
        if ctx.state.counter("furniture", ctx.now().date()) >= cfg.max_furniture_per_day:
            return f"daily furniture cap reached ({cfg.max_furniture_per_day})"
        return None

    def _furniture_upgrade(self, ctx: Context, index: int, frame: Frame, target
                           ) -> tuple[bool, Frame, Screen]:
        """House-style sheet (no header Upgrade, "%" progress bar): the user chose to upgrade the
        furniture so the house progresses. HOLDING its Upgrade button repeats the upgrade, so the
        loop is: hold (FURNITURE_HOLD_SECONDS), take a fresh frame, check the sheet is still the
        same House sheet with the furniture Upgrade offered, read the %, and decide again. The sheet
        stays open between holds. If a hold does not raise the % one fallback tap is made. It stops
        when a teal header Upgrade appears (returns screen BUILDING_INFO: the caller continues with
        the normal Upgrade flow, sheet still open), when the % has not risen for
        FURNITURE_MAX_STALLS consecutive actions, when the screen changes or is unrecognised, or at
        the caps (`max_furniture_holds_per_run`, `max_furniture_per_day`). Any other exit presses
        BACK (bounded) and never taps again. Returns (an action was made, last frame, last screen).
        """
        today = ctx.now().date()
        pct = screens.house_progress(frame)
        ctx.log.info("slot %d: house-style sheet without a header Upgrade, progress %s; upgrading "
                     "its furniture by holding the button", index,
                     f"{pct}%" if pct is not None else "unread")
        acted = progressed = False
        stalls = 0
        kind = "sheet"
        while kind == "sheet":
            room = self._furniture_room(ctx)
            if room:
                ctx.log.warning("slot %d: %s; stopping", index, room)
                break
            self._furniture_actions += 1
            ctx.state.bump("furniture", today)
            acted = True
            self._hold(ctx, target, f"furniture Upgrade hold, slot {index}")
            kind, frame, target, new_pct = self._read_house(ctx, target)
            rose = kind == "sheet" and _rose(pct, new_pct)
            if kind == "sheet" and not rose and self._furniture_room(ctx) is None:
                ctx.log.info("slot %d: the hold did not raise the progress; one fallback tap", index)
                self._furniture_actions += 1
                ctx.state.bump("furniture", today)
                self._tap(ctx, target, f"furniture Upgrade fallback tap, slot {index}",
                          allow_furniture=True)
                kind, frame, target, new_pct = self._read_house(ctx, target)
                rose = kind == "sheet" and _rose(pct, new_pct)
            if kind == "sheet":
                ctx.log.info("slot %d: house progress %s -> %s", index,
                             "?" if pct is None else f"{pct}%",
                             "?" if new_pct is None else f"{new_pct}%")
                progressed = progressed or rose
                stalls = 0 if rose else stalls + 1
                if new_pct is not None:
                    pct = new_pct
                if stalls >= FURNITURE_MAX_STALLS:
                    ctx.log.info("slot %d: progress stopped rising; stopping", index)
                    break
                if pct is not None and pct >= 100:
                    ctx.log.info("slot %d: house at 100%% but no header Upgrade yet; stopping", index)
                    break
        if kind == "header":
            ctx.log.info("slot %d: a teal header Upgrade appeared; continuing with the normal "
                         "Upgrade flow", index)
            return acted, frame, Screen.BUILDING_INFO
        if kind == "other":
            ctx.log.warning("slot %d: the sheet changed or the screen is unrecognised; not touching "
                            "anything, backing out", index)
        # soon again while progress is being made; otherwise the normal schedule
        ctx.state.furniture_recheck = (ctx.now() + timedelta(seconds=FURNITURE_RECHECK_SECONDS)
                                       if progressed else None)
        if not acted:
            self._save_shot(ctx, f"construction-slot{index}-abort")
        navigation.ensure_home(ctx)  # BACK out of the sheet (bounded), never another tap
        return acted, frame, Screen.HOME

    def _read_house(self, ctx: Context, previous):
        """Fresh frame after a furniture action -> (kind, frame, target, percent). kind: "sheet"
        (same House sheet, furniture Upgrade offered again at the same place), "header" (a teal
        header Upgrade appeared) or "other" (anything else)."""
        frame, screen = self._resolve(ctx, FURNITURE_FRAME, FURNITURE_FRAME)
        if screen == Screen.BUILDING_INFO:
            return "header", frame, None, None
        if screen == Screen.UNKNOWN:
            target = screens.parse_furniture_upgrade(frame)
            if target is not None and _near(target.box, previous.box):
                return "sheet", frame, target, screens.house_progress(frame)
        return "other", frame, None, None

    def _hold(self, ctx: Context, target, reason: str) -> None:
        """Long press, only ever on the furniture Upgrade (the gate re-checks the frame too)."""
        if target is None or target.kind != "nav" or target.name != "furniture_upgrade":
            raise NavigationError(f"refused: construction only holds the furniture Upgrade ({reason})")
        navigation.hold(ctx, target, FURNITURE_HOLD_SECONDS, reason)

    def _open_upgrade_from_menu(self, ctx: Context, index: int, frame: Frame
                                ) -> tuple[Frame, Screen | None]:
        """Floating hex menu -> tap its 'Upgrade' hex (once) -> next screen (info sheet,
        requirements or Get More). screen None means the slot was aborted (backed out with
        Android BACK, never a tap)."""
        hexagon = screens.parse_upgrade_hex(frame)
        if hexagon is None:
            self._note_camp_wanted(ctx, index, frame)
            self._abort_slot(ctx, index, "building menu without a usable Upgrade hex", frame)
            return frame, None
        ctx.log.info("slot %d: building menu, tapping its Upgrade hex", index)
        self._tap(ctx, hexagon, f"Upgrade hex on building menu, slot {index}")
        frame, screen = self._resolve(ctx, AFTER_MENU_UPGRADE,
                                      {Screen.UPGRADE, Screen.GET_MORE, Screen.BUILDING_INFO})
        if screen in (Screen.UPGRADE, Screen.GET_MORE, Screen.BUILDING_INFO):
            return frame, screen
        self._abort_slot(ctx, index, f"menu Upgrade hex tapped but screen is {screen.name}", frame)
        return frame, None

    def _note_camp_wanted(self, ctx: Context, index: int, frame: Frame) -> None:
        """A troop camp menu with no Upgrade hex means the camp is busy training. Construction
        outranks troops, so remember the camp: troop training leaves that type alone (it only
        collects finished troops) until the camp is free and this task has upgraded it."""
        menu = screens.parse_building_menu(frame)
        troop = CAMP_TROOP.get(re.sub(r"\s+", "", getattr(menu, "title", "") or "").lower())
        if troop is None:
            ctx.log.info("slot %d: menu without Upgrade is not a recognised troop camp "
                         "(title %r)", index, getattr(menu, "title", None))
            return
        end = ctx.state.training_end.get(troop)
        if end is None or end <= ctx.now():
            ctx.log.info("slot %d: %s camp menu has no Upgrade hex but it is not known to be "
                         "training; not holding troops for it", index, troop)
            return
        ctx.state.camp_wanted[troop] = self._prev_wanted.get(troop, ctx.now())
        ctx.log.info("slot %d: the %s camp is busy training and is next to upgrade; troop "
                     "training will hold %s until it is upgraded", index, troop, troop)

    def _open_upgrade_from_sheet(self, ctx: Context, index: int, frame: Frame
                                 ) -> tuple[Frame, Screen | None]:
        """Building info sheet -> tap its header 'Upgrade' -> next screen. Returns
        (frame, screen); screen None means the slot was aborted (already backed out)."""
        frame, ok = self._dismiss_hand(ctx, index, frame, Screen.BUILDING_INFO)
        if not ok:
            return frame, None
        info = screens.parse_building_info(frame)
        if info is None or info.upgrade_button is None:
            self._abort_slot(ctx, index, "building info sheet without a usable Upgrade button",
                             frame)
            return frame, None
        ctx.log.info("slot %d: building info sheet %r, opening its Upgrade", index, info.title)
        self._tap(ctx, info.upgrade_button, f"Upgrade on building info sheet, slot {index}")
        frame, screen = self._resolve(ctx, AFTER_INFO_UPGRADE, {Screen.UPGRADE, Screen.GET_MORE})
        if screen in (Screen.UPGRADE, Screen.GET_MORE):
            return frame, screen
        self._abort_slot(ctx, index, f"info sheet Upgrade tapped but screen is {screen.name}",
                         frame)
        return frame, None

    def _shortfall_first(self, ctx: Context, index: int, frame: Frame) -> bool:
        """Get More reached before the Upgrade screen: Replenish All once, then continue."""
        if not self._replenish(ctx, frame):
            return self._abort_slot(ctx, index, "resource shortfall not resolved", frame)
        frame, screen = navigation.screenshot_and_identify(ctx)
        if screen != Screen.UPGRADE:
            return self._abort_slot(ctx, index, f"expected Upgrade screen after Replenish All, "
                                    f"saw {screen.name}", frame)
        return self._upgrade(ctx, index, frame, replenished=True)

    def _upgrade(self, ctx: Context, index: int, frame: Frame, replenished: bool = False) -> bool:
        frame, ok = self._dismiss_hand(ctx, index, frame, Screen.UPGRADE)
        if not ok:
            return False
        info = screens.parse_upgrade_screen(frame)
        if info is None or info.upgrade_button is None:
            return self._abort_slot(ctx, index, "no Upgrade button (blocked prerequisite or "
                                    "unrecognised screen)", frame)
        duration = info.upgrade_duration
        ctx.log.info("slot %d: upgrading %r%s", index, info.title,
                     f", takes {duration}" if duration else "")
        self._tap(ctx, info.upgrade_button, f"Upgrade, slot {index}")
        frame, screen = self._resolve(ctx, AFTER_UPGRADE,
                                      {Screen.GET_MORE, Screen.HOME, Screen.HOME_PANEL_OPEN})

        if screen == Screen.GET_MORE:
            if replenished:
                return self._abort_slot(ctx, index, "still short after Replenish All", frame)
            if not self._replenish(ctx, frame):
                return self._abort_slot(ctx, index, "resource shortfall not resolved", frame)
            frame, screen = navigation.screenshot_and_identify(ctx)
            if screen != Screen.UPGRADE:
                return self._abort_slot(ctx, index, f"expected Upgrade screen after "
                                        f"Replenish All, saw {screen.name}", frame)
            info = screens.parse_upgrade_screen(frame)
            if info is None or info.upgrade_button is None:
                return self._abort_slot(ctx, index, "no Upgrade button after Replenish All", frame)
            duration = duration or info.upgrade_duration
            self._tap(ctx, info.upgrade_button, f"Upgrade again after Replenish All, slot {index}")
            frame, screen = self._resolve(ctx, AFTER_UPGRADE,
                                          {Screen.GET_MORE, Screen.HOME, Screen.HOME_PANEL_OPEN})
            if screen == Screen.GET_MORE:
                return self._abort_slot(ctx, index, "still short after Replenish All", frame)

        if screen in (Screen.HOME, Screen.HOME_PANEL_OPEN):
            if duration is not None:
                ctx.state.queue_end[str(index)] = ctx.now() + duration
            ctx.log.info("slot %d: upgrade started", index)
            return True
        return self._abort_slot(ctx, index, f"Upgrade tapped but screen is {screen.name}; "
                                "not touching anything unrecognised", frame)

    def _dismiss_hand(self, ctx: Context, index: int, frame: Frame, screen: Screen
                      ) -> tuple[Frame, bool]:
        """Tutorial hand over a popup: tap the verified blank header spot once (per screen and
        attempt), then re-read. Same popup -> carry on with the label path (the colour fallback
        copes if the hand stayed). Anything else means the window closed: back out, abort the
        slot (ok False). Without a hand or a verified spot nothing is tapped."""
        if screen in self._dismissed:
            return frame, True
        target = screens.parse_dismiss_hand(frame)
        if target is None:
            return frame, True
        self._dismissed.add(screen)
        ctx.log.info("slot %d: tutorial hand over the %s, tapping a blank spot to dismiss it",
                     index, screen.name)
        self._tap(ctx, target, f"dismiss tutorial hand on {screen.name}, slot {index}")
        frame2, screen2 = self._resolve(ctx, AFTER_DISMISS, {screen})
        if screen2 == screen:
            ctx.log.info("slot %d: hand %s", index,
                         "gone" if screens.parse_dismiss_hand(frame2) is None else "still there")
            return frame2, True
        self._abort_slot(ctx, index, f"dismissing the hand left the {screen.name} "
                         f"(now {screen2.name})", frame2)
        return frame2, False

    def _abort_slot(self, ctx: Context, index: int, why: str, frame: Frame | None = None) -> bool:
        ctx.log.warning("slot %d aborted: %s", index, why)
        self._save_shot(ctx, f"construction-slot{index}-abort")
        navigation.ensure_home(ctx)
        return False

    # ------------------------------------------------------------ shortfall
    def _replenish(self, ctx: Context, frame: Frame) -> bool:
        """Press Replenish All on the Get More dialog. True = back on the Upgrade screen
        with the requirement met. Never buys, never taps per-item Use."""
        cfg = self.config.tasks.construction
        today = ctx.now().date()
        used = ctx.state.counter("replenish", today)
        if not cfg.replenish:
            ctx.log.info("shortfall: replenish disabled in config")
            return False
        if used >= cfg.max_replenish_per_day:
            ctx.log.warning("shortfall: daily Replenish All cap reached (%d)", cfg.max_replenish_per_day)
            return False
        info = screens.parse_get_more(frame)
        if info is None or info.replenish_all is None:
            ctx.log.warning("shortfall: no Replenish All button found")
            return False
        ctx.log.info("shortfall: %s have %s need %s", info.resource or "?", info.have, info.need)
        self._tap(ctx, info.replenish_all, f"Replenish All ({info.resource or 'resource'})")
        ctx.state.bump("replenish", today)
        frame, screen = self._resolve(ctx, AFTER_REPLENISH, {Screen.UPGRADE, Screen.UNKNOWN})
        if screen == Screen.UNKNOWN:
            ctx.log.warning("shortfall: unrecognised screen after Replenish All; touching nothing")
            return False
        if screen == Screen.GET_MORE:
            after = screens.parse_get_more(frame)
            enough = (after is not None and after.have is not None and after.need is not None
                      and after.have >= after.need)
            if not enough:
                ctx.log.warning("shortfall: backpack items did not cover it (have %s need %s)",
                                getattr(after, "have", None), getattr(after, "need", None))
                return False
            self._tap(ctx, after.close_x, "close Get More dialog")
            frame, screen = navigation.wait_for(ctx, {Screen.UPGRADE})
        return screen == Screen.UPGRADE

    # ------------------------------------------------------------ helpers
    def _tap(self, ctx: Context, target, reason: str, allow_furniture: bool = False) -> None:
        """The only tap path of this task: only Upgrade / Replenish All buttons, and never the
        tech-research or reconnect targets, even if a parser returned them."""
        if target is not None:
            if target.kind == "button" and target.name not in ALLOWED_BUTTONS:
                raise NavigationError(f"refused: construction never taps button {target.name!r} "
                                      f"({reason})")
            if target.kind == "nav" and target.name == "furniture_upgrade" and not allow_furniture:
                raise NavigationError(f"refused: furniture Upgrade only inside its own flow ({reason})")
            if target.kind == "nav" and target.name in FORBIDDEN_NAV:
                raise NavigationError(f"refused: construction never taps {target.name!r} ({reason})")
        navigation.tap(ctx, target, reason)

    def _resolve(self, ctx: Context, expected: set[Screen], definitive: set[Screen]
                 ) -> tuple[Frame, Screen]:
        """wait_for, plus one patient re-check when the settled screen is not a real answer
        yet (camera still moving, dialog still closing)."""
        frame, screen = navigation.wait_for(ctx, expected)
        if screen not in definitive:
            ctx.sleep(GRACE_SECONDS)
            frame2, screen2 = navigation.screenshot_and_identify(ctx)
            if screen2 in definitive:
                return frame2, screen2
        return frame, screen

    def _save_shot(self, ctx: Context, tag: str) -> None:
        try:
            import cv2

            frame = getattr(ctx.device, "last_frame", None)
            if frame is None:
                return
            d = self.config.shots_dir
            d.mkdir(parents=True, exist_ok=True)
            path = d / f"{ctx.now().strftime('%Y%m%d-%H%M%S')}-{tag}.png"
            cv2.imwrite(str(path), frame.image)
            ctx.log.info("saved screenshot %s", path)
        except Exception:  # noqa: BLE001 - best effort
            ctx.log.debug("could not save screenshot", exc_info=True)


def _rose(before: int | None, after: int | None) -> bool:
    return after is not None and after > (-1 if before is None else before)


def _near(a, b, tol: int = 25) -> bool:
    return all(abs(p - q) <= tol for p, q in zip(a, b))


class _Progress:
    def __init__(self) -> None:
        self.filled: list[int] = []
        self.unfilled: list[int] = []
        self.idle: list[str] = []  # queues read idle at the start (kept if the run aborts)

    def notes(self) -> str:
        parts = []
        if self.filled:
            parts.append(f"filled queue(s) {self.filled}")
        if self.unfilled:
            parts.append(f"could not fill queue(s) {self.unfilled}")
        return "; ".join(parts)
