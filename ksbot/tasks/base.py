"""Task interface shared by the runner and all tasks."""
from __future__ import annotations

import logging
import random
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Protocol

from ksbot.config import Config
from ksbot.state import State


@dataclass
class Context:
    """Everything a task needs."""

    device: Any
    gate: Any
    config: Config
    state: State
    log: logging.Logger
    live: bool
    now: Callable[[], datetime]
    sleep: Callable[[float], None]
    rng: random.Random


@dataclass
class TaskResult:
    status: str  # "ok" | "skipped" | "failed" | "aborted" | "dry_run_stopped"
    next_due: datetime | None  # when this task next needs attention; None = unknown -> runner fallback
    notes: str = ""


class Task(Protocol):
    name: str

    def next_due(self, state: State, now: datetime) -> datetime | None: ...

    def run(self, ctx: Context) -> TaskResult: ...
