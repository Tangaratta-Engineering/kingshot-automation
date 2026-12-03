"""Polite handling of the "account logged in on another device" screen (Screen.DISCONNECTED).

Logging in here kicks the user's phone session, so the bot never reconnects at once:

* first sight: screenshot + ALERT, no tap, re-check after `reconnect.wait_minutes`;
* still there after the wait: tap 'Reconnect' (TapGate only), then wait for the game to load;
* seen again within `kick_window_minutes` of a reconnect (we were kicked straight back, so the
  user is playing): no tap, back off by the ladder `backoff_minutes` (15, 30, 60, 60, ...),
  then tap Reconnect directly if the screen is still there;
* the ladder resets after `stable_minutes` connected without a kick;
* never tapped while a NO_RECONNECT file exists, in dry-run, in observe-only, or past
  `max_reconnects_per_day` (local day). The STOP file is handled by the runner before this.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from ksbot import navigation
from ksbot.screens import Screen

WATCH_SECONDS = 120  # after a reconnect, wake at least this often until the kick window ends
LOAD_POLL_SECONDS = 5.0
LOAD_BACK_AFTER_SECONDS = 45.0  # only start ensure_home (Back presses) once loading had this long


class Reconnector:
    def __init__(self, runner) -> None:
        self.r = runner
        self._dry_next: datetime | None = None  # dry-run never persists its "would tap" timing

    # ------------------------------------------------------------ helpers
    @property
    def cfg(self):
        return self.r.config.reconnect

    def _ladder(self) -> tuple:
        return tuple(self.cfg.backoff_minutes)

    def _shot(self, frame, tag: str) -> None:
        try:
            import cv2

            d = self.r.config.shots_dir
            d.mkdir(parents=True, exist_ok=True)
            path = d / f"{self.r.now().strftime('%Y%m%d-%H%M%S')}-DISCONNECTED-{tag}.png"
            cv2.imwrite(str(path), frame.image)
            self.r.log.info("saved disconnect screenshot %s", path)
        except Exception:  # noqa: BLE001 - best effort only
            self.r.log.debug("could not save disconnect screenshot", exc_info=True)

    def _wake(self, st, at: datetime, reason: str) -> tuple[datetime, str]:
        st.disconnected_until = at
        self.r._save()
        return at, reason

    # ------------------------------------------------------------ not disconnected
    def screen_ok(self, now: datetime) -> None:
        """Called on every cycle whose screen is not DISCONNECTED."""
        st, cfg = self.r.state, self.cfg
        changed = False
        self._dry_next = None
        if st.disconnect_first_seen is not None or st.disconnected_until is not None:
            self.r.log.info("disconnect screen is gone; carrying on")
            st.disconnect_first_seen = None
            st.disconnected_until = None
            changed = True
        if (st.reconnect_step and st.last_reconnect_at is not None
                and now - st.last_reconnect_at >= timedelta(minutes=cfg.stable_minutes)):
            self.r.log.info("connected %d min without a kick; reconnect backoff ladder reset",
                            cfg.stable_minutes)
            st.reconnect_step = 0
            changed = True
        if changed:
            self.r._save()

    def watch_cap(self, now: datetime, wake_at: datetime) -> datetime:
        """Shorten a normal wake while the kick window after a reconnect is still open, so a
        kick straight back is noticed as one."""
        last = self.r.state.last_reconnect_at
        if last is not None and now - last <= timedelta(minutes=self.cfg.kick_window_minutes):
            return min(wake_at, now + timedelta(seconds=WATCH_SECONDS))
        return wake_at

    # ------------------------------------------------------------ disconnected
    def handle(self, frame, now: datetime) -> tuple[datetime, str]:
        """The cycle saw DISCONNECTED. Returns (next wake, reason)."""
        st = self.r.state
        if st.disconnect_first_seen is None:
            return self._first_sight(frame, now)
        due = self._dry_next or st.disconnected_until
        if due is not None and due > now:
            return due, "disconnect re-check"
        return self._after_wait(frame, now)

    def _first_sight(self, frame, now: datetime) -> tuple[datetime, str]:
        st, cfg, log = self.r.state, self.cfg, self.r.log
        last = st.last_reconnect_at
        if (st.reconnect_step and last is not None
                and now - last >= timedelta(minutes=cfg.stable_minutes)):
            st.reconnect_step = 0
        st.disconnect_first_seen = now
        ladder = self._ladder()
        if last is not None and now - last <= timedelta(minutes=cfg.kick_window_minutes):
            idx = min(st.reconnect_step, len(ladder) - 1)
            wait = ladder[idx]
            st.reconnect_step = min(idx + 1, len(ladder) - 1)
            self._shot(frame, "kicked-back")
            log.warning("ALERT: kicked straight back out %.0f min after reconnecting (the account "
                        "is in use elsewhere); NOT reconnecting, backing off %d min (ladder step %d)",
                        (now - last).total_seconds() / 60, wait, idx + 1)
            return self._wake(st, now + timedelta(minutes=wait), f"kick backoff {wait} min")
        wait = cfg.wait_minutes
        self._shot(frame, "first-seen")
        log.warning("ALERT: disconnected - account logged in on another device; not tapping "
                    "anything, re-checking in %d min (then Reconnect if still shown)", wait)
        return self._wake(st, now + timedelta(minutes=wait), f"disconnect wait {wait} min")

    def _after_wait(self, frame, now: datetime) -> tuple[datetime, str]:
        st, cfg, log, r = self.r.state, self.cfg, self.r.log, self.r
        wait = timedelta(minutes=cfg.wait_minutes)
        if r.config.no_reconnect_file.exists():
            log.warning("disconnected, but %s exists: not tapping Reconnect (re-check in %d min)",
                        r.config.no_reconnect_file.name, cfg.wait_minutes)
            return self._wake(st, now + wait, "NO_RECONNECT file present")
        if r.observe_only or r.gate is None:
            log.info("observe-only: would tap Reconnect, not tapping (re-check in %d min)",
                     cfg.wait_minutes)
            return self._wake(st, now + wait, "observe-only: no reconnect")
        today = now.date()
        done = st.counter("reconnects", today)
        if done >= cfg.max_reconnects_per_day:
            step = timedelta(minutes=self._ladder()[-1])
            log.warning("ALERT: reconnect limit reached (%d today); not tapping Reconnect, "
                        "re-check in %d min", done, int(step.total_seconds() // 60))
            return self._wake(st, now + step, "reconnect limit reached")
        target = r.screens.parse_reconnect_button(frame)
        if target is None:
            mins = r.config.scheduling.disconnected_backoff_minutes
            log.warning("ALERT: disconnected but the Reconnect button was not found; backing off "
                        "%d min", mins)
            r._failure_shot("reconnect-button-not-found")
            return self._wake(st, now + timedelta(minutes=mins), "Reconnect button not found")
        ctx = r._context()
        try:
            navigation.tap(ctx, target, "Reconnect after the wait")
        except navigation.DryRunStop:
            log.info("DRY-RUN: would tap Reconnect (nothing sent)")
            self._dry_next = now + wait
            return self._dry_next, "dry-run: would tap Reconnect"
        except navigation.NavigationError as e:
            log.warning("Reconnect tap refused: %s; re-check in %d min", e, cfg.wait_minutes)
            return self._wake(st, now + wait, "Reconnect tap refused")
        n = st.bump("reconnects", today)
        st.last_reconnect_at = now
        st.disconnect_first_seen = None
        st.disconnected_until = None
        self._dry_next = None
        r._save()
        log.info("Reconnect tapped (%d today); waiting up to %d s for the game to load",
                 n, cfg.load_wait_seconds)
        self._await_loaded(ctx)
        return r.now() + timedelta(seconds=max(r.config.scheduling.min_sleep_seconds, 30)), \
            "after reconnect"

    def _await_loaded(self, ctx) -> None:
        """Bounded wait for the city after the Reconnect tap. Only polls at first (loading
        screens are not touched); once loading has taken a while, the usual ensure_home recovery
        runs (known popups closed, at most 3 Back presses, never a tap on an unknown screen)."""
        r, log = self.r, self.r.log
        elapsed, recovered = 0.0, False
        while elapsed <= self.cfg.load_wait_seconds:
            try:
                frame = r.device.screenshot()
                screen = r.screens.identify(frame)
            except Exception as e:  # noqa: BLE001 - ADB flake: the next cycle deals with it
                log.warning("reconnect: screen read failed while loading: %s", e)
                return
            name = getattr(screen, "name", str(screen))
            if name == Screen.HOME.name:
                log.info("reconnected: the game is back in the city")
                return
            if name == Screen.DISCONNECTED.name:
                log.warning("reconnect: still on the disconnect screen after the tap")
                return
            if not recovered and (elapsed >= LOAD_BACK_AFTER_SECONDS or name not in (
                    Screen.UNKNOWN.name,)):
                recovered = True
                try:
                    navigation.ensure_home(ctx)
                    log.info("reconnected: the game is back in the city")
                    return
                except navigation.NavigationError as e:  # incl. GaveUp, bounded
                    log.warning("reconnect: could not reach the city yet: %s", e)
                    return
                except Exception as e:  # noqa: BLE001 - incl. DryRunStop (cannot happen live)
                    log.warning("reconnect: recovery stopped: %r", e)
                    return
            r.sleep(LOAD_POLL_SECONDS)
            elapsed += LOAD_POLL_SECONDS
        log.warning("reconnect: the city did not show within %d s", self.cfg.load_wait_seconds)
