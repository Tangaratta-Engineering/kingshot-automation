"""Persistent bot state (state.json). Atomic writes; corrupt files are kept as state.json.bad."""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

log = logging.getLogger("ksbot.state")


def _dt(value: str | None) -> datetime | None:
    if not value:
        return None
    d = datetime.fromisoformat(value)
    return d if d.tzinfo else d.astimezone()  # naive -> assume local


def _iso(d: datetime | None) -> str | None:
    return d.isoformat() if d else None


@dataclass
class TaskRecord:
    last_run: datetime | None = None
    last_result: str | None = None
    consecutive_failures: int = 0


@dataclass
class State:
    queue_end: dict[str, datetime] = field(default_factory=dict)  # queue index -> build end time
    queue_idle_expiry: datetime | None = None  # when the VIP queue locks again
    queue_idle: list[str] = field(default_factory=list)  # queues last seen idle but unfilled
    training_end: dict[str, datetime] = field(default_factory=dict)  # troop type -> training end
    training_idle: list[str] = field(default_factory=list)  # types last seen idle but unfilled
    research_end: datetime | None = None  # Tech Research row countdown / chosen research end
    furniture_recheck: datetime | None = None  # re-check soon after a furniture Upgrade (builder queue)
    camp_wanted: dict[str, datetime] = field(default_factory=dict)  # troop type -> when construction
    # found its camp (Barracks/Stable/Range) busy training; troop training leaves that type alone
    research_idle: bool = False  # Tech Research last seen idle but not started
    auto_join_expiry: datetime | None = None
    tasks: dict[str, TaskRecord] = field(default_factory=dict)
    counters: dict[str, dict[str, int]] = field(default_factory=dict)  # "YYYY-MM-DD" -> name -> n
    disconnected_until: datetime | None = None  # next re-check of the disconnect screen
    disconnect_first_seen: datetime | None = None  # set while a disconnect episode is open
    last_reconnect_at: datetime | None = None
    reconnect_step: int = 0  # next index into reconnect.backoff_minutes
    last_error: str | None = None

    def task(self, name: str) -> TaskRecord:
        return self.tasks.setdefault(name, TaskRecord())

    def counter(self, name: str, day: date) -> int:
        return self.counters.get(day.isoformat(), {}).get(name, 0)

    def bump(self, name: str, day: date, by: int = 1) -> int:
        d = self.counters.setdefault(day.isoformat(), {})
        d[name] = d.get(name, 0) + by
        return d[name]

    def camps_held(self, now: datetime, max_age_hours: float = 12.0) -> set[str]:
        """Troop types whose camp construction wants to upgrade (entries older than the cap are
        ignored so a missed clear can never stop a troop type for good)."""
        return {t for t, since in self.camp_wanted.items()
                if (now - since).total_seconds() < max_age_hours * 3600}

    def prune_counters(self, today: date, keep_days: int = 7) -> None:
        for key in list(self.counters):
            try:
                if (today - date.fromisoformat(key)).days >= keep_days:
                    del self.counters[key]
            except ValueError:
                del self.counters[key]

    # -- serialisation -------------------------------------------------
    def to_dict(self) -> dict:
        return {
            "queue_end": {k: _iso(v) for k, v in self.queue_end.items()},
            "queue_idle_expiry": _iso(self.queue_idle_expiry),
            "queue_idle": list(self.queue_idle),
            "training_end": {k: _iso(v) for k, v in self.training_end.items()},
            "training_idle": list(self.training_idle),
            "research_end": _iso(self.research_end),
            "furniture_recheck": _iso(self.furniture_recheck),
            "camp_wanted": {k: _iso(v) for k, v in self.camp_wanted.items()},
            "research_idle": self.research_idle,
            "auto_join_expiry": _iso(self.auto_join_expiry),
            "tasks": {
                n: {
                    "last_run": _iso(t.last_run),
                    "last_result": t.last_result,
                    "consecutive_failures": t.consecutive_failures,
                }
                for n, t in self.tasks.items()
            },
            "counters": self.counters,
            "disconnected_until": _iso(self.disconnected_until),
            "disconnect_first_seen": _iso(self.disconnect_first_seen),
            "last_reconnect_at": _iso(self.last_reconnect_at),
            "reconnect_step": self.reconnect_step,
            "last_error": self.last_error,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "State":
        s = cls()
        s.queue_end = {str(k): _dt(v) for k, v in (d.get("queue_end") or {}).items() if v}
        s.queue_idle_expiry = _dt(d.get("queue_idle_expiry"))
        s.queue_idle = [str(k) for k in (d.get("queue_idle") or [])]
        s.training_end = {str(k): _dt(v) for k, v in (d.get("training_end") or {}).items() if v}
        s.training_idle = [str(k) for k in (d.get("training_idle") or [])]
        s.research_end = _dt(d.get("research_end"))
        s.furniture_recheck = _dt(d.get("furniture_recheck"))
        s.camp_wanted = {str(k): _dt(v) for k, v in (d.get("camp_wanted") or {}).items() if v}
        s.research_idle = bool(d.get("research_idle", False))
        s.auto_join_expiry = _dt(d.get("auto_join_expiry"))
        for n, t in (d.get("tasks") or {}).items():
            s.tasks[n] = TaskRecord(
                _dt(t.get("last_run")), t.get("last_result"), int(t.get("consecutive_failures", 0))
            )
        s.counters = {
            str(day): {str(k): int(v) for k, v in c.items()} for day, c in (d.get("counters") or {}).items()
        }
        s.disconnected_until = _dt(d.get("disconnected_until"))
        s.disconnect_first_seen = _dt(d.get("disconnect_first_seen"))
        s.last_reconnect_at = _dt(d.get("last_reconnect_at"))
        s.reconnect_step = max(0, int(d.get("reconnect_step", 0)))
        s.last_error = d.get("last_error")
        return s

    def save(self, path: Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)

    @classmethod
    def load(cls, path: Path) -> "State":
        path = Path(path)
        if not path.exists():
            return cls()
        try:
            return cls.from_dict(json.loads(path.read_text(encoding="utf-8")))
        except (ValueError, TypeError, AttributeError, OSError) as e:
            bad = path.with_name(path.name + ".bad")
            log.warning("state file %s is corrupt (%s); keeping it as %s and starting fresh", path, e, bad)
            try:
                os.replace(path, bad)
            except OSError:
                pass
            return cls()
