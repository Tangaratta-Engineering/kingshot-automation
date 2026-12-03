"""Cross-process mutual exclusion: one process at a time may tap the game.

An OS file lock on a small file (msvcrt.locking on Windows, fcntl.flock elsewhere so tests run
anywhere). The OS drops the lock when the owning process dies for any reason, so a crashed bot
never leaves a stale lock behind. Byte 0 is the locked byte; the holder's pid / start time /
mode are written as JSON from byte 1 on, which other processes can read while the lock is held
(Windows locks are mandatory, so the locked byte itself is never read).

Standard library only: supervisor.py imports this too.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

try:  # Windows
    import msvcrt
except ImportError:  # pragma: no cover - exercised on non-Windows only
    msvcrt = None
    import fcntl

POLL_SECONDS = 3.0
LOG_EVERY_SECONDS = 60.0


@dataclass(frozen=True)
class Holder:
    pid: int | None
    started: str  # local ISO time, "" if unknown
    mode: str

    def describe(self) -> str:
        who = f"pid {self.pid}" if self.pid is not None else "pid unknown"
        since = f", started {self.started}" if self.started else ""
        mode = f", {self.mode}" if self.mode else ""
        return f"{who}{since}{mode}"


class InstanceLock:
    """Non-blocking try-lock on `path`; see `acquire_waiting` for the queueing behaviour."""

    def __init__(self, path: str | Path, mode: str = "") -> None:
        self.path = Path(path)
        self.mode = mode
        self._fh = None

    @property
    def held(self) -> bool:
        return self._fh is not None

    def try_acquire(self) -> bool:
        """True if this object now holds the lock (also when it already did)."""
        if self._fh is not None:
            return True
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(self.path), os.O_RDWR | os.O_CREAT, 0o644)
        fh = os.fdopen(fd, "r+b", buffering=0)
        try:
            self._lock(fh)
        except OSError:
            fh.close()
            return False
        self._fh = fh
        info = {"pid": os.getpid(), "started": datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S"),
                "mode": self.mode}
        fh.seek(0)
        fh.write(b"L" + json.dumps(info).encode("utf-8"))
        fh.truncate()
        return True

    def release(self) -> None:
        fh, self._fh = self._fh, None
        if fh is None:
            return
        try:
            fh.seek(0)
            fh.write(b"L")  # drop the holder info before the lock is gone
            fh.truncate()
            self._unlock(fh)
        finally:
            fh.close()

    def holder(self) -> Holder | None:
        """Who wrote the lock file last (meaningful while someone holds it); None if unreadable."""
        try:
            with open(self.path, "rb") as f:
                f.seek(1)
                data = json.loads(f.read().decode("utf-8"))
            pid = data.get("pid")
            return Holder(pid if isinstance(pid, int) else None, str(data.get("started", "")),
                          str(data.get("mode", "")))
        except (OSError, ValueError, AttributeError):
            return None

    def __enter__(self) -> "InstanceLock":
        if not self.try_acquire():
            raise OSError("lock is held by another process")
        return self

    def __exit__(self, *exc) -> None:
        self.release()

    @staticmethod
    def _lock(fh) -> None:
        if msvcrt is not None:
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:  # pragma: no cover - non-Windows
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    @staticmethod
    def _unlock(fh) -> None:
        if msvcrt is not None:
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:  # pragma: no cover - non-Windows
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


ACQUIRED, TIMEOUT, STOPPED = "acquired", "timeout", "stopped"


def acquire_waiting(
    lock: InstanceLock,
    *,
    timeout_seconds: float,
    stop: Callable[[], bool] = lambda: False,
    log: Callable[[str], None] = lambda msg: None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    poll_seconds: float = POLL_SECONDS,
    log_every_seconds: float = LOG_EVERY_SECONDS,
) -> tuple[str, Holder | None]:
    """Queue for the lock: poll every few seconds until it is free (ACQUIRED), the timeout
    passes (TIMEOUT) or `stop()` turns true (STOPPED, checked before every attempt). Returns
    (outcome, last holder seen). Logs the first wait immediately, then every `log_every_seconds`."""
    start = clock()
    last_logged: float | None = None
    holder: Holder | None = None
    while True:
        if stop():
            return STOPPED, holder
        if lock.try_acquire():
            return ACQUIRED, holder
        holder = lock.holder() or holder
        now = clock()
        if now - start >= timeout_seconds:
            return TIMEOUT, holder
        if last_logged is None or now - last_logged >= log_every_seconds:
            who = holder.pid if holder and holder.pid is not None else "unknown"
            log(f"waiting for another bot instance (pid {who}); queued {int(now - start)}s, "
                f"giving up after {int(timeout_seconds)}s")
            last_logged = now
        sleep(min(poll_seconds, start + timeout_seconds - now))
