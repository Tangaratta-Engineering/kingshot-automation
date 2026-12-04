"""Tech Research task: keep the Academy's Growth tree researching.

Flow per cycle: open the growth panel and read the Tech Research row (recording a busy row's
end time). If it is Idle (or Completed: collect through the tick hex and the building at the
camera first, exactly like troop training): tap its arrow, which moves the camera to the Academy
and shows the floating Details / Upgrade / Research menu; tap the Research hex; on the Growth tree
pick the FIRST available node top to bottom (skip MAX, locked and cut-off nodes); tap it; on the
node popup check the cost (an unreadable cost or a missing teal Research button means: close
the popup and try the next node; never buy, never gems). A SHORT cost with the teal Research
button present goes through the same resource flow as construction: tap Research (it spends
nothing when short), expect the "Get More" dialog, tap "Replenish All" ONCE (never a per-item
"Use", never anything with a gem price), close the dialog and re-read the popup; if the cost is
now met tap Research once more, otherwise close the popup and try the next node. At most one
Replenish All per node, `tasks.tech_research.max_replenish_per_day` per day on research's OWN
counter (`research_replenish` in state, independent of construction's; 0 = never: a short node is
simply skipped and Research is not tapped), and after ONE Replenish All that did not make the
cost met, no more Replenish All that day (`research_replenish_failed`, cleared when one helps). Otherwise tap the teal Research
button; read the countdown on the in-progress bar as the end time and tap its teal Help button
once (if `tap_help`). When nothing is available on screen the task swipes down, at most
`max_swipes` times, only on the tree, checking by frame difference that the tree moved, then
gives up with a log line.

Only the buttons named "Research" (the popup's) and, inside the shortfall flow only, "Replenish
All", plus navigation targets, are ever tapped. The orange Finish (gems), the red "-" cancel
button, Speedups, "Use", "Go" and every other button are refused by `_tap` even if a buggy
parser returned them. Anything unexpected (unknown screen, an unread
popup) backs out through navigation.ensure_home (bounded Android BACK on unknown screens,
never a tap).
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

from ksbot import navigation, screens
from ksbot.model import Frame, Target
from ksbot.navigation import DryRunStop, NavigationError
from ksbot.screens import Screen
from ksbot.state import State
from ksbot.tasks.base import Context, TaskResult

log = logging.getLogger("ksbot.tech_research")

ALLOWED_BUTTONS = frozenset({"Research"})
ALLOWED_NAV = frozenset({
    "panel_open_tab", "panel_close_tab", "panel_town_tab", "queue_arrow", "queue_check",
    "building_at_camera", "menu_research_hex", "tech_node", "research_help", "tech_growth_tab", "tech_economy_tab",
    "tech_battle_tab", "dialog_close_x",
    "back_arrow",
})
GRACE_SECONDS = 3.0

_AFTER_ARROW = {Screen.BUILDING_MENU, Screen.TECH_TREE, Screen.TECH_NODE_POPUP, Screen.HOME,
                Screen.HOME_PANEL_OPEN, Screen.UNKNOWN}
_AFTER_HEX = {Screen.TECH_TREE, Screen.BUILDING_MENU, Screen.HOME, Screen.UNKNOWN}
_AFTER_NODE = {Screen.TECH_NODE_POPUP, Screen.TECH_TREE, Screen.UNKNOWN}
_AFTER_RESEARCH = {Screen.TECH_TREE, Screen.TECH_NODE_POPUP, Screen.HOME, Screen.UNKNOWN}
_AFTER_SHORT_RESEARCH = _AFTER_RESEARCH | {Screen.GET_MORE}
_AFTER_REPLENISH = {Screen.GET_MORE, Screen.TECH_NODE_POPUP, Screen.TECH_TREE, Screen.UNKNOWN}
_AFTER_LEAVE_GET_MORE = {Screen.TECH_NODE_POPUP, Screen.TECH_TREE, Screen.UNKNOWN}


class TechResearchTask:
    name = "tech_research"

    def __init__(self, config) -> None:
        self.config = config

    # ------------------------------------------------------------ scheduling
    def next_due(self, state: State, now: datetime) -> datetime | None:
        return self._due(state, state.task(self.name).last_run, now)

    def _due(self, state: State, last_run: datetime | None, now: datetime) -> datetime | None:
        if last_run is None:
            return now  # never ran: look at the row; an observed end time says nothing about idle
        candidates = []
        if state.research_end is not None:
            candidates.append(state.research_end)
        if state.research_idle:
            fallback = timedelta(minutes=self.config.scheduling.fallback_recheck_minutes)
            candidates.append(last_run + fallback)  # idle but could not start: slow retry
        return min(candidates) if candidates else None

    # ------------------------------------------------------------ run
    def run(self, ctx: Context) -> TaskResult:
        try:
            return self._run(ctx)
        except DryRunStop as e:
            return TaskResult("dry_run_stopped", None, str(e))
        except NavigationError as e:
            ctx.log.warning("tech research aborted: %s", e)
            self._save_shot(ctx, "tech-aborted")
            if not isinstance(e, navigation.GaveUp):
                try:
                    navigation.ensure_home(ctx)
                except (NavigationError, DryRunStop) as e2:
                    ctx.log.warning("tech research: could not get back home: %s", e2)
            return TaskResult("aborted", None, str(e))

    def _run(self, ctx: Context) -> TaskResult:
        frame = navigation.open_building_panel(ctx)
        row = screens.parse_tech_row(frame)
        if row is None:
            self._save_shot(ctx, "tech-no-row")
            self._close(ctx)
            return TaskResult("failed", None, "no Tech Research row read (screenshot saved)")
        self._record(ctx, row)
        if row.state == "busy":
            self._close(ctx)
            return TaskResult("ok", self._due(ctx.state, ctx.now(), ctx.now()), "research already running")
        if row.state not in ("idle", "completed"):
            self._close(ctx)
            return TaskResult("skipped", None, f"Tech Research row is {row.state}; not touching it")

        if row.state == "completed" and row.check is not None:
            row = self._collect(ctx, row)
            if row is None:
                return TaskResult("aborted", None, "could not collect the finished research")
        started = self._start(ctx, row)
        ctx.state.research_idle = not started
        self._close(ctx)
        done = ctx.now()
        return TaskResult("ok" if started else "skipped", self._due(ctx.state, done, done),
                          "research started" if started else "no research started")

    # ------------------------------------------------------------ panel
    def _record(self, ctx: Context, row) -> None:
        st, now = ctx.state, ctx.now()
        if row.state == "busy":
            if row.remaining is not None:
                st.research_end = now + row.remaining
                ctx.log.info("tech research busy, ends %s", st.research_end.strftime("%H:%M:%S"))
            else:
                ctx.log.info("tech research busy, timer not read")
            st.research_idle = False
        elif row.state in ("idle", "completed"):
            st.research_end = None
            ctx.log.info("tech research %s (%s)", row.state, row.label)
        else:
            ctx.log.info("tech research in an unknown state (%s); not touching it", row.label)

    def _close(self, ctx: Context) -> None:
        try:
            navigation.ensure_home(ctx)
        except DryRunStop as e:
            ctx.log.info("%s", e)  # reading finished; only the closing tap was simulated

    # ------------------------------------------------------------ completed row
    def _collect(self, ctx: Context, row):
        """Tick hex -> (city view: tap the building at the camera once) -> re-read the panel.
        Returns the fresh Idle row, or None when it is not Idle after collecting."""
        self._tap(ctx, row.check, "collect completed research")
        frame, screen = self._resolve(ctx, _AFTER_ARROW, {Screen.HOME_PANEL_OPEN, Screen.BUILDING_MENU,
                                                          Screen.TECH_TREE})
        if screen == Screen.HOME:  # camera moved to the Academy: a bubble may float over it
            frame, screen = navigation.screenshot_and_identify(ctx)  # fresh frame for the gate
            target = screens.parse_building_at_camera(frame, after_tap=True) \
                if screen == Screen.HOME else None
            if target is not None:
                ctx.log.info("tech research: city view after the tick; tapping the building once")
                self._tap(ctx, target, "collect research by tapping the building")
                self._resolve(ctx, _AFTER_ARROW, {Screen.HOME_PANEL_OPEN, Screen.BUILDING_MENU,
                                                  Screen.TECH_TREE})
        navigation.ensure_home(ctx)
        frame = navigation.open_building_panel(ctx)
        again = screens.parse_tech_row(frame)
        if again is not None:
            self._record(ctx, again)
        if again is None or again.state != "idle" or again.arrow is None:
            ctx.log.warning("tech research: row is not Idle after collecting (%s); not tapping again",
                            getattr(again, "state", "no row"))
            self._close(ctx)
            return None
        return again

    # ------------------------------------------------------------ start a research
    def _start(self, ctx: Context, row) -> bool:
        """arrow -> Academy menu -> Research hex -> tree -> node -> popup -> Research. True when
        the research was started (end time recorded)."""
        if row.arrow is None:
            ctx.log.warning("tech research: no arrow found; skipping")
            return False
        self._tap(ctx, row.arrow, "queue arrow, tech research")
        frame, screen = self._resolve(ctx, _AFTER_ARROW, {Screen.BUILDING_MENU, Screen.TECH_TREE})
        if screen == Screen.HOME:  # no menu: a bubble may float over the Academy, tap it once
            frame, screen = navigation.screenshot_and_identify(ctx)
            target = screens.parse_building_at_camera(frame, after_tap=True) \
                if screen == Screen.HOME else None
            if target is not None:
                ctx.log.info("tech research: city view after the arrow; tapping the building once")
                self._tap(ctx, target, "tap the Academy at the camera")
                frame, screen = self._resolve(ctx, _AFTER_ARROW, {Screen.BUILDING_MENU, Screen.TECH_TREE})
        if screen == Screen.BUILDING_MENU:
            hexagon = screens.parse_research_hex(frame)
            if hexagon is None:
                return self._abort(ctx, "Academy menu without a usable Research hex")
            ctx.log.info("tech research: Academy menu, tapping its Research hex")
            self._tap(ctx, hexagon, "Research hex on the Academy menu")
            frame, screen = self._resolve(ctx, _AFTER_HEX, {Screen.TECH_TREE})
        if screen != Screen.TECH_TREE:
            return self._abort(ctx, f"expected the Tech Research tree, saw {screen.name}; "
                               "not touching anything unrecognised")
        return self._research_over_tabs(ctx, frame)

    def _research_over_tabs(self, ctx: Context, frame: Frame) -> bool:
        """Try each configured tab in order (select it, scan, bounded swipes, nodes) and stop at
        the first research that starts. The tree opens on the last viewed tab, so the selected
        tab is read first and tapped only when it is not the wanted one (once per tab)."""
        for tab in self.config.tasks.tech_research.tabs:
            if screens.selected_tab(frame.image, screens.ocr(frame.image)) != tab:
                target = screens.find_tech_tab(frame, tab)
                if target is None:
                    ctx.log.info("tech research: no %s tab to tap; skipping it", tab)
                    continue
                ctx.log.info("tech research: opening the %s tab", tab)
                self._tap(ctx, target, f"{tab} tab")
                frame, screen = self._resolve(ctx, {Screen.TECH_TREE, Screen.UNKNOWN},
                                              {Screen.TECH_TREE})
                if screen != Screen.TECH_TREE:
                    return self._abort(ctx, f"expected the tree after the {tab} tab, saw "
                                       f"{screen.name}")
                if screens.selected_tab(frame.image, screens.ocr(frame.image)) != tab:
                    ctx.log.info("tech research: the %s tab did not open; not tapping it again", tab)
                    continue
            outcome, frame = self._research_on_tab(ctx, frame, tab)
            if outcome == "started":
                return True
            if outcome == "abort":
                return False
        ctx.log.info("tech research: no research available on any tree (%s)",
                     ", ".join(self.config.tasks.tech_research.tabs))
        return False

    def _research_on_tab(self, ctx: Context, frame: Frame, tab: str):
        """First available node top to bottom, bounded swipes (budget per tab). Returns
        ("started" | "none" | "abort", last frame)."""
        cfg = self.config.tasks.tech_research
        tried: set = set()
        swipes = 0
        while True:
            nodes = screens.find_tech_nodes(frame)
            ctx.log.info("tech tree [%s]: %d node(s) %s", tab, len(nodes), [n.state for n in nodes])
            cand = next((n for n in nodes if n.state == "available" and n.target is not None
                         and (n.name, n.level) not in tried), None)
            if cand is not None:
                tried.add((cand.name, cand.level))
                ctx.log.info("tech tree [%s]: trying %r (%s/%s)", tab, cand.name, cand.level,
                             cand.max_level)
                outcome = self._try_node(ctx, cand)
                if outcome == "started":
                    return "started", frame
                if outcome == "abort":
                    return "abort", frame
                frame, screen = navigation.screenshot_and_identify(ctx)  # back on the tree
                if screen != Screen.TECH_TREE:
                    self._abort(ctx, f"expected the tree after closing the popup, saw {screen.name}")
                    return "abort", frame
                continue
            if swipes >= cfg.max_swipes:
                ctx.log.info("tech research: no research available on the %s tree (%d node(s) "
                             "seen, %d swipe(s) used)", tab, len(nodes), swipes)
                return "none", frame
            swipes += 1
            before = frame
            ctx.log.info("tech tree [%s]: nothing available on screen; swiping down (%d/%d)", tab,
                         swipes, cfg.max_swipes)
            navigation.swipe(ctx, f"scroll the {tab} tree, {swipes}/{cfg.max_swipes}")
            frame, screen = navigation.screenshot_and_identify(ctx)
            if screen != Screen.TECH_TREE:
                self._abort(ctx, f"expected the tree after a swipe, saw {screen.name}")
                return "abort", frame
            if not screens.tree_moved(before, frame):
                ctx.log.info("tech research: the %s tree did not move after the swipe; no research "
                             "available on it", tab)
                return "none", frame

    def _try_node(self, ctx: Context, node) -> str:
        """Tap a node, judge its popup. "started" | "skipped" (popup closed, tree again) |
        "abort" (backed out)."""
        try:
            self._tap(ctx, node.target, f"tech node {node.name!r}")
        except NavigationError as e:
            if "refused" in str(e):  # e.g. the gem guard on an icon: the tap never happened
                ctx.log.info("tech tree: node %r not tappable (%s); trying the next", node.name, e)
                return "skipped"
            raise
        frame, screen = self._resolve(ctx, _AFTER_NODE, {Screen.TECH_NODE_POPUP, Screen.TECH_TREE})
        if screen == Screen.TECH_TREE:
            ctx.log.info("tech tree: node %r opened no popup; trying the next", node.name)
            return "skipped"
        if screen != Screen.TECH_NODE_POPUP:
            self._abort(ctx, f"unexpected screen {screen.name} after tapping a node")
            return "abort"
        popup = screens.parse_tech_popup(frame)
        if self._can_replenish_for(ctx, popup):
            return self._try_short_node(ctx, node, popup)
        problem = self._popup_problem(popup)
        if problem:
            ctx.log.info("tech tree: %r skipped: %s", node.name, problem)
            self._close_popup(ctx, popup)
            return "skipped"
        ctx.log.info("tech tree: researching %r, takes %s", popup.title, popup.duration)
        self._tap(ctx, popup.research_button, f"Research, {popup.title}")
        return self._after_research(ctx, popup)

    def _after_research(self, ctx: Context, popup) -> str:
        """Research was tapped on a popup whose cost is met: expect the tree with the bar."""
        frame, screen = self._resolve(ctx, _AFTER_RESEARCH, {Screen.TECH_TREE})
        if screen == Screen.TECH_NODE_POPUP:
            self._abort(ctx, "Research was tapped but the popup is still open; not tapping again")
            return "abort"
        if screen != Screen.TECH_TREE:
            self._abort(ctx, f"unexpected screen {screen.name} after Research")
            return "abort"
        bar = screens.parse_research_bar(frame)
        remaining = getattr(bar, "remaining", None) or popup.duration
        ctx.state.research_end = ctx.now() + remaining if remaining is not None else None
        ctx.log.info("tech research started, ends %s",
                     ctx.state.research_end.strftime("%H:%M:%S") if remaining is not None
                     else "(time not read)")
        if self.config.tasks.tech_research.tap_help:
            help_btn = getattr(bar, "help_button", None)
            if help_btn is None:
                ctx.log.info("tech research: no Help button read on the bar; not tapping")
            else:
                try:
                    self._tap(ctx, help_btn, "Help on the research bar (once)")
                except NavigationError as e:
                    if "refused" not in str(e):
                        raise
                    ctx.log.info("tech research: Help not tapped (%s); the research is running", e)
        return "started"

    # ------------------------------------------------------------ short cost: Replenish All
    def _can_replenish_for(self, ctx: Context, popup) -> bool:
        """A readable popup with a SHORT cost and the teal Research button, while today's
        Replenish All budget is not used up. Anything else keeps the plain skip behaviour."""
        if popup is None or not popup.shortfall or not popup.costs or popup.research_button is None:
            return False
        cap = self.config.tasks.tech_research.max_replenish_per_day
        day = ctx.now().date()
        if ctx.state.counter("research_replenish_failed", day) > 0:
            ctx.log.info("tech tree: short cost; Replenish All did not help earlier today; "
                         "skipping the node without replenishing")
            return False
        used = ctx.state.counter("research_replenish", day)  # research's own, not construction's
        if cap <= 0 or used >= cap:
            ctx.log.info("tech tree: short cost, Replenish All not allowed (cap %d, used %d); "
                         "skipping the node", cap, used)
            return False
        return True

    def _try_short_node(self, ctx: Context, node, popup) -> str:
        """Short cost: Research (spends nothing) -> Get More -> Replenish All once -> close the
        dialog -> popup again -> Research once more if the cost is now met. Anything else closes
        the popup (skipped) or backs out (abort)."""
        ctx.log.info("tech tree: %r has a short cost; Research -> Get More -> Replenish All once",
                     node.name)
        self._tap(ctx, popup.research_button, f"Research (short cost), {popup.title}")
        frame, screen = self._resolve(ctx, _AFTER_SHORT_RESEARCH, {Screen.TECH_TREE, Screen.GET_MORE})
        if screen == Screen.TECH_NODE_POPUP:
            ctx.log.info("tech tree: %r: Research on a short cost showed no Get More; closing", node.name)
            frame, _ = navigation.screenshot_and_identify(ctx)  # fresh frame for the gate
            self._close_popup(ctx, screens.parse_tech_popup(frame))
            return "skipped"
        if screen == Screen.TECH_TREE:  # it started after all
            return self._after_research(ctx, popup)
        if screen != Screen.GET_MORE:
            self._abort(ctx, f"unexpected screen {screen.name} after Research on a short cost")
            return "abort"
        info = screens.parse_get_more(frame)
        if info is None or info.replenish_all is None:
            ctx.log.info("tech tree: %r: no Replenish All on Get More; leaving it", node.name)
            return self._leave_get_more(ctx, frame, node, retry=False)
        ctx.log.info("tech tree: %s have %s need %s", info.resource or "?", info.have, info.need)
        self._tap(ctx, info.replenish_all, f"Replenish All ({info.resource or 'resource'})",
                  allow_replenish=True)
        day = ctx.now().date()
        ctx.state.bump("research_replenish", day)
        # Pessimistic: counts as "did not help" until the cost is seen met (cleared in
        # _after_get_more), so every failure path (still short, unknown screen, abort) stops
        # further Replenish All for the rest of the day.
        ctx.state.bump("research_replenish_failed", day)
        frame, screen = self._resolve(ctx, _AFTER_REPLENISH, {Screen.TECH_NODE_POPUP, Screen.TECH_TREE,
                                                              Screen.UNKNOWN})
        if screen == Screen.GET_MORE:  # the dialog stays open: close it (X, else bounded BACK)
            frame, screen = navigation.screenshot_and_identify(ctx)  # fresh frame for the gate
            if screen != Screen.GET_MORE:
                return self._after_get_more(ctx, frame, screen, node, retry=True)
            return self._leave_get_more(ctx, frame, node, retry=True)
        return self._after_get_more(ctx, frame, screen, node, retry=True)

    def _leave_get_more(self, ctx: Context, frame: Frame, node, retry: bool) -> str:
        info = screens.parse_get_more(frame)
        x = getattr(info, "close_x", None)
        if x is not None:
            self._tap(ctx, x, "close Get More dialog")
        else:
            navigation.back(ctx, "close Get More dialog")
        frame, screen = self._resolve(ctx, _AFTER_LEAVE_GET_MORE, {Screen.TECH_NODE_POPUP,
                                                                    Screen.TECH_TREE})
        return self._after_get_more(ctx, frame, screen, node, retry)

    def _after_get_more(self, ctx: Context, frame: Frame, screen: Screen, node, retry: bool) -> str:
        """Back from the dialog: the popup (re-read it; Research once more if met and `retry`,
        else close it) or the tree. Never taps Replenish All again."""
        if screen == Screen.TECH_TREE:
            return "skipped"
        if screen != Screen.TECH_NODE_POPUP:
            self._abort(ctx, f"unexpected screen {screen.name} after the Get More dialog")
            return "abort"
        again = screens.parse_tech_popup(frame)
        problem = "no Replenish All taken" if not retry else self._popup_problem(again)
        if problem:
            ctx.log.info("tech tree: %r skipped: %s", node.name, problem)
            self._close_popup(ctx, again)
            return "skipped"
        ctx.log.info("tech tree: cost now met for %r; tapping Research once more", node.name)
        day = ctx.now().date()
        ctx.state.bump("research_replenish_failed", day,
                       -ctx.state.counter("research_replenish_failed", day))  # it helped
        self._tap(ctx, again.research_button, f"Research after Replenish All, {again.title}")
        return self._after_research(ctx, again)

    @staticmethod
    def _popup_problem(popup) -> str | None:
        if popup is None:
            return "popup not parsed"
        if popup.shortfall:
            return "resource shortfall (not buying)"
        if not popup.costs:
            return "no resource costs read (unreadable is unsafe)"
        if popup.research_button is None:
            return "no teal Research button"
        return None

    def _close_popup(self, ctx: Context, popup) -> None:
        """Close the node popup with its X (or BACK when there is none), via ensure_home's rules
        but stopping as soon as the tree shows."""
        x = getattr(popup, "close_x", None)
        if x is not None:
            self._tap(ctx, x, "close tech node popup")
        else:
            navigation.back(ctx, "close tech node popup")
        self._resolve(ctx, {Screen.TECH_TREE, Screen.TECH_NODE_POPUP, Screen.UNKNOWN},
                      {Screen.TECH_TREE})

    def _abort(self, ctx: Context, why: str) -> bool:
        ctx.log.warning("tech research aborted: %s", why)
        self._save_shot(ctx, "tech-abort")
        navigation.ensure_home(ctx)
        return False

    # ------------------------------------------------------------ helpers
    def _tap(self, ctx: Context, target: Target | None, reason: str,
             allow_replenish: bool = False) -> None:
        """The only tap path of this task. Buttons other than Research never get through;
        "Replenish All" only when the shortfall flow asks for it (allow_replenish)."""
        if target is not None:
            if target.kind == "button":
                if target.name == "Replenish All" and allow_replenish:
                    pass
                elif target.name not in ALLOWED_BUTTONS:
                    raise NavigationError(f"refused: tech research never taps button "
                                          f"{target.name!r} ({reason})")
            elif target.kind == "nav":
                if target.name not in ALLOWED_NAV:
                    raise NavigationError(f"refused: tech research never taps {target.name!r} "
                                          f"({reason})")
            else:
                raise NavigationError(f"refused: unknown target kind {target.kind!r} ({reason})")
        navigation.tap(ctx, target, reason)

    def _resolve(self, ctx: Context, expected: set, definitive: set) -> tuple[Frame, Screen]:
        """wait_for, plus one patient re-check when the settled screen is not a real answer yet."""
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
