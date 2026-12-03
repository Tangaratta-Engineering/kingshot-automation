"""Auto-Join task: keep the alliance Auto-Join (auto rally) armed.

Auto-Join runs for a limited time (~8 h countdown) and then lapses. Flow per cycle: go to
the War screen, whose bottom button reads "Auto-Join" (off) or "Auto-joining..." with the
countdown above it. While running with at least the threshold left, the time is read there
and no tap is needed. Otherwise open the Auto-Join dialog, read the "time remaining" line, and
  * running with plenty left -> record the expiry, close;
  * Locked, or running with less than the threshold left -> tap Enable / Restart once, read
    the dialog again and only count the re-arm if the countdown is back near full;
  * unreadable -> touch nothing but the close button.

The only button this task ever taps (besides navigation) is info.rearm_button, and only when
its name is Enable or Restart. Stop is never tapped: the parser never returns it, and the
task refuses anything else as a second line of defence. A failed re-arm is never retried in
the same cycle.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

from ksbot import navigation, screens
from ksbot.model import Frame
from ksbot.navigation import DryRunStop, NavigationError
from ksbot.screens import AutoJoinInfo, Screen
from ksbot.state import State
from ksbot.tasks.base import Context, TaskResult

log = logging.getLogger("ksbot.auto_join")

REARM_BUTTONS = frozenset({"Enable", "Restart"})


class AutoJoinTask:
    name = "auto_join"

    def __init__(self, config) -> None:
        self.config = config

    @property
    def _cfg(self):
        return self.config.tasks.auto_join

    @property
    def _threshold(self) -> timedelta:
        return timedelta(minutes=self._cfg.rearm_threshold_minutes)

    @property
    def _min_accepted(self) -> timedelta:
        return (timedelta(hours=self._cfg.expected_full_hours)
                - timedelta(minutes=self._cfg.verify_tolerance_minutes))

    # ------------------------------------------------------------ scheduling
    def next_due(self, state: State, now: datetime) -> datetime | None:
        if state.auto_join_expiry is None:
            return None
        return state.auto_join_expiry - self._threshold

    # ------------------------------------------------------------ run
    def run(self, ctx: Context) -> TaskResult:
        seen = ["not reached"]
        try:
            return self._run(ctx, seen)
        except DryRunStop as e:
            ctx.log.info("auto-join dry-run: %s", e)
            return TaskResult("dry_run_stopped", None, f"{seen[0]}; {e}")
        except NavigationError as e:
            ctx.log.warning("auto-join aborted: %s", e)
            if not isinstance(e, navigation.GaveUp):
                try:
                    navigation.ensure_home(ctx)
                except (NavigationError, DryRunStop) as e2:
                    ctx.log.warning("auto-join: could not get back home: %s", e2)
            return TaskResult("aborted", None, f"{e}; {seen[0]}")

    def _run(self, ctx: Context, seen: list[str]) -> TaskResult:
        frame, screen = navigation.goto_war(ctx)
        if screen == Screen.WAR:
            # The War screen shows the state itself: "Auto-Join" (off) or "Auto-joining..."
            # with the countdown above it. Only open the dialog when re-arming is needed.
            war = screens.parse_war_auto_join(frame)
            now = ctx.now()
            if war.state == "running":
                seen[0] = f"auto-join running (War screen), remaining {_fmt_opt(war.remaining)}"
                ctx.log.info("auto-join: %s", seen[0])
                if war.remaining is None:
                    ctx.log.warning("auto-join: countdown unreadable on the War screen; "
                                    "touching nothing but navigation")
                    self._close(ctx)
                    return TaskResult("skipped", None,
                                      seen[0] + "; countdown unreadable, nothing tapped")
                ctx.state.auto_join_expiry = now + war.remaining
                if war.remaining >= self._threshold:
                    ctx.log.info("auto-join: decision = leave running (expires %s)",
                                 ctx.state.auto_join_expiry.strftime("%H:%M:%S"))
                    self._close(ctx)
                    return TaskResult("ok", self.next_due(ctx.state, now),
                                      seen[0] + "; left running")
            else:
                seen[0] = f"auto-join {war.state} (War screen)"
                ctx.log.info("auto-join: %s", seen[0])
            frame = navigation.open_auto_join_dialog(ctx, frame)
        info = screens.parse_auto_join(frame)
        now = ctx.now()
        seen[0] = self._describe(info)
        ctx.log.info("auto-join: %s", seen[0])

        if info.state == "running" and info.remaining is not None:
            ctx.state.auto_join_expiry = now + info.remaining
            if info.remaining >= self._threshold:
                ctx.log.info("auto-join: decision = leave running (expires %s)",
                             ctx.state.auto_join_expiry.strftime("%H:%M:%S"))
                self._close(ctx, info)
                return TaskResult("ok", self.next_due(ctx.state, now), seen[0] + "; left running")
        elif info.state == "unknown":
            ctx.log.warning("auto-join: countdown unreadable; touching nothing but close")
            self._close(ctx, info)
            return TaskResult("skipped", None, seen[0] + "; countdown unreadable, nothing tapped")

        return self._rearm(ctx, info, seen)

    # ------------------------------------------------------------ re-arm
    def _rearm(self, ctx: Context, info: AutoJoinInfo, seen: list[str]) -> TaskResult:
        button = info.rearm_button
        if button is None:
            ctx.log.warning("auto-join: needs re-arming but no Enable/Restart button found")
            self._close(ctx, info)
            return TaskResult("failed", None, seen[0] + "; no Enable/Restart button found")
        if button.name not in REARM_BUTTONS:
            # Stop (or anything else) must never be tapped.
            raise NavigationError(f"refusing to tap {button.name!r}: only Enable/Restart allowed")

        ctx.log.info("auto-join: decision = re-arm via %s", button.name)
        seen[0] += f"; would tap {button.name}"
        navigation.tap(ctx, button, f"auto-join {button.name}")
        seen[0] = seen[0].replace(f"; would tap {button.name}", f"; tapped {button.name}")

        frame, _ = navigation.wait_for(ctx, {Screen.AUTO_JOIN})
        after = screens.parse_auto_join(frame)
        now = ctx.now()
        ctx.log.info("auto-join after %s: %s", button.name, self._describe(after))
        if after.state == "running" and after.remaining is not None:
            ctx.state.auto_join_expiry = now + after.remaining
            if after.remaining >= self._min_accepted:
                self._close(ctx, after)
                return TaskResult("ok", self.next_due(ctx.state, now),
                                  f"re-armed via {button.name}; countdown {_fmt(after.remaining)}")
            note = f"countdown only {_fmt(after.remaining)} after {button.name} (want >= {_fmt(self._min_accepted)})"
        else:
            note = f"countdown not readable as running after {button.name} (state {after.state})"
        ctx.log.warning("auto-join: re-arm NOT verified: %s; not retrying this cycle", note)
        self._close(ctx, after)
        return TaskResult("failed", None, note)

    # ------------------------------------------------------------ helpers
    def _close(self, ctx: Context, info: AutoJoinInfo | None = None) -> None:
        try:
            navigation.ensure_home(ctx)
        except DryRunStop as e:
            ctx.log.info("%s", e)  # reading finished; only the closing tap was simulated

    @staticmethod
    def _describe(info: AutoJoinInfo) -> str:
        rem = _fmt(info.remaining) if info.remaining is not None else "n/a"
        return f"auto-join {info.state}, remaining {rem}, position {info.position or 'n/a'}"


def _fmt_opt(td: timedelta | None) -> str:
    return _fmt(td) if td is not None else "n/a"


def _fmt(td: timedelta) -> str:
    s = int(td.total_seconds())
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"
