"""Typed configuration loaded from YAML. Unknown keys are errors.

There is deliberately no dry-run/live key: live mode comes only from the --live CLI flag.
"""
from __future__ import annotations

from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

import yaml


class ConfigError(ValueError):
    pass


def _check(section: str, name: str, value: Any, default: Any) -> Any:
    """Validate `value` against the type of `default`; return the normalised value."""
    where = f"{section}.{name}"
    if isinstance(default, bool):
        if not isinstance(value, bool):
            raise ConfigError(f"{where}: expected true/false, got {value!r}")
    elif isinstance(default, int):
        if isinstance(value, bool) or not isinstance(value, int):
            raise ConfigError(f"{where}: expected an integer, got {value!r}")
    elif isinstance(default, float):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ConfigError(f"{where}: expected a number, got {value!r}")
        value = float(value)
    elif isinstance(default, str):
        if not isinstance(value, str) or not value:
            raise ConfigError(f"{where}: expected a non-empty string, got {value!r}")
    elif isinstance(default, tuple) and default and isinstance(default[0], str):
        if not (isinstance(value, (list, tuple)) and value and all(isinstance(v, str) for v in value)):
            raise ConfigError(f"{where}: expected a non-empty list of names, got {value!r}")
        value = tuple(value)
    elif isinstance(default, tuple):
        ok = (
            isinstance(value, (list, tuple))
            and (len(value) >= 1 if where.endswith("backoff_minutes") else len(value) == len(default))
            and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in value)
        )
        if not ok:
            raise ConfigError(f"{where}: expected a list of {len(default)} numbers, got {value!r}")
        value = tuple(value)
    return value


def _section(cls: type, raw: Any, name: str):
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ConfigError(f"{name}: expected a mapping, got {type(raw).__name__}")
    known = {f.name: f for f in fields(cls)}
    unknown = sorted(set(raw) - set(known))
    if unknown:
        raise ConfigError(f"{name}: unknown key(s) {', '.join(unknown)}")
    defaults = cls()
    kwargs = {k: _check(name, k, v, getattr(defaults, k)) for k, v in raw.items()}
    return cls(**kwargs)


@dataclass
class AdbConfig:
    path: str = r"C:\Program Files\BlueStacks_nxt\HD-Adb.exe"
    serial: str = "127.0.0.1:5575"


@dataclass
class GameConfig:
    package: str = "com.run.tower.defense"


@dataclass
class SafetyConfig:
    max_taps_per_cycle: int = 30
    max_taps_per_hour: int = 120
    stop_file: str = "STOP"

    def __post_init__(self) -> None:
        if self.max_taps_per_cycle < 1 or self.max_taps_per_hour < 1:
            raise ConfigError("safety: tap limits must be >= 1")


@dataclass
class SchedulingConfig:
    fallback_recheck_minutes: int = 30
    wake_jitter_seconds: tuple = (20, 90)
    min_sleep_seconds: int = 60
    disconnected_backoff_minutes: int = 60
    observe_interval_minutes: int = 5
    # Queue for the single-instance tap lock (ksbot.lock) at most this long, then exit (code 4).
    lock_wait_minutes: int = 20

    def __post_init__(self) -> None:
        lo, hi = self.wake_jitter_seconds
        if lo < 0 or hi < lo:
            raise ConfigError("scheduling.wake_jitter_seconds: need 0 <= low <= high")
        if self.fallback_recheck_minutes < 1 or self.disconnected_backoff_minutes < 1:
            raise ConfigError("scheduling: minute values must be >= 1")
        if self.min_sleep_seconds < 0 or self.observe_interval_minutes < 1:
            raise ConfigError("scheduling: min_sleep_seconds >= 0 and observe_interval_minutes >= 1")
        if self.lock_wait_minutes < 0:
            raise ConfigError("scheduling.lock_wait_minutes must be >= 0")


@dataclass
class ReconnectConfig:
    """Rules for the "logged in on another device" screen (see ksbot/reconnect.py)."""
    wait_minutes: int = 5  # first sight: do nothing this long, then tap Reconnect if still there
    kick_window_minutes: int = 5  # seen again this soon after a reconnect = kicked straight back
    backoff_minutes: tuple = (15, 30, 60)  # waits after each kick; the last value repeats
    stable_minutes: int = 30  # connected this long without a kick resets the ladder
    max_reconnects_per_day: int = 12  # Reconnect taps per local day (0 = never tap)
    no_reconnect_file: str = "NO_RECONNECT"  # while this file exists Reconnect is never tapped
    load_wait_seconds: int = 90  # after tapping, wait up to this long for the game to load

    def __post_init__(self) -> None:
        if self.wait_minutes < 1 or self.kick_window_minutes < 0 or self.stable_minutes < 0:
            raise ConfigError("reconnect: wait_minutes >= 1, kick_window_minutes/stable_minutes >= 0")
        if any(m < 1 for m in self.backoff_minutes):
            raise ConfigError("reconnect.backoff_minutes: every step must be >= 1")
        if self.max_reconnects_per_day < 0 or self.load_wait_seconds < 0:
            raise ConfigError("reconnect: max_reconnects_per_day and load_wait_seconds must be >= 0")


@dataclass
class ConstructionConfig:
    enabled: bool = True
    max_attempts_per_slot: int = 2
    replenish: bool = True
    max_replenish_per_day: int = 10
    # taps on a furniture "Upgrade" (House-style sheets with no header Upgrade) per local day
    # hard brake: furniture holds + fallback taps per local day (each counts as one action)
    max_furniture_per_day: int = 100
    # furniture holds + fallback taps in one construction run
    max_furniture_holds_per_run: int = 6

    def __post_init__(self) -> None:
        if self.max_furniture_holds_per_run < 0:
            raise ConfigError("tasks.construction.max_furniture_holds_per_run must be >= 0")
        if self.max_replenish_per_day < 0:
            raise ConfigError("tasks.construction.max_replenish_per_day must be >= 0")
        if self.max_furniture_per_day < 0:
            raise ConfigError("tasks.construction.max_furniture_per_day must be >= 0")


@dataclass
class AutoJoinConfig:
    enabled: bool = True
    rearm_threshold_minutes: int = 60
    expected_full_hours: int = 8
    # after Enable/Restart the countdown must read at least expected_full_hours minus this
    verify_tolerance_minutes: int = 15


@dataclass
class TroopTrainingConfig:
    enabled: bool = True  # verified live; set false in config.yml to turn it off
    infantry: bool = True
    cavalry: bool = True
    archer: bool = True
    max_attempts_per_type: int = 1
    promote: bool = False  # promote the lowest promotable tier instead of training new troops
    promote_min_troops: int = 1  # only promote a tier holding at least this many troops

    def __post_init__(self) -> None:
        if self.promote_min_troops < 1:
            raise ConfigError("tasks.troop_training.promote_min_troops must be >= 1")
        if self.max_attempts_per_type < 1:
            raise ConfigError("tasks.troop_training.max_attempts_per_type must be >= 1")


@dataclass
class TechResearchConfig:
    enabled: bool = True  # first live run still pending (see README); set false in config.yml to turn it off
    max_swipes: int = 4  # bounded downward drags PER TAB when no node is available on screen
    tap_help: bool = True  # tap the teal Help button once after a research starts
    # Replenish All taps per local day on a short research cost, on research's OWN state counter
    # ('research_replenish'; construction's budget is separate). 0 = never replenish
    max_replenish_per_day: int = 3
    # trees to try, in order, until one research starts ("battle" is the third tab, the War tree)
    tabs: tuple = ("growth", "economy", "battle")

    def __post_init__(self) -> None:
        # 3 tabs x 4 swipes = the gate's hard cap of 12 swipes per cycle
        if not 0 <= self.max_swipes <= 4:
            raise ConfigError("tasks.tech_research.max_swipes must be between 0 and 4")
        if self.max_replenish_per_day < 0:
            raise ConfigError("tasks.tech_research.max_replenish_per_day must be >= 0")
        bad = [t for t in self.tabs if t not in ("growth", "economy", "battle")]
        if bad or len(set(self.tabs)) != len(self.tabs):
            raise ConfigError("tasks.tech_research.tabs: use growth / economy / battle, each once "
                              f"(got {list(self.tabs)})")


@dataclass
class TasksConfig:
    construction: ConstructionConfig = field(default_factory=ConstructionConfig)
    troop_training: TroopTrainingConfig = field(default_factory=TroopTrainingConfig)
    tech_research: TechResearchConfig = field(default_factory=TechResearchConfig)
    auto_join: AutoJoinConfig = field(default_factory=AutoJoinConfig)


@dataclass
class PathsConfig:
    logs: str = "logs"
    state: str = "state.json"
    shots: str = "logs/shots"
    lock: str = "ksbot.lock"


@dataclass
class Config:
    adb: AdbConfig = field(default_factory=AdbConfig)
    game: GameConfig = field(default_factory=GameConfig)
    safety: SafetyConfig = field(default_factory=SafetyConfig)
    scheduling: SchedulingConfig = field(default_factory=SchedulingConfig)
    tasks: TasksConfig = field(default_factory=TasksConfig)
    reconnect: ReconnectConfig = field(default_factory=ReconnectConfig)
    paths: PathsConfig = field(default_factory=PathsConfig)
    root: Path = field(default_factory=lambda: Path.cwd())

    def _p(self, rel: str) -> Path:
        p = Path(rel)
        return p if p.is_absolute() else self.root / p

    @property
    def logs_dir(self) -> Path:
        return self._p(self.paths.logs)

    @property
    def state_path(self) -> Path:
        return self._p(self.paths.state)

    @property
    def shots_dir(self) -> Path:
        return self._p(self.paths.shots)

    @property
    def lock_path(self) -> Path:
        return self._p(self.paths.lock)

    @property
    def stop_file(self) -> Path:
        return self._p(self.safety.stop_file)

    @property
    def no_reconnect_file(self) -> Path:
        return self._p(self.reconnect.no_reconnect_file)


def config_from_dict(raw: Any, root: Path | None = None) -> Config:
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ConfigError("config: top level must be a mapping")
    top = {"adb", "game", "safety", "scheduling", "tasks", "reconnect", "paths"}
    unknown = sorted(set(raw) - top)
    if unknown:
        raise ConfigError(f"config: unknown key(s) {', '.join(unknown)}")
    tasks_raw = raw.get("tasks") or {}
    if not isinstance(tasks_raw, dict):
        raise ConfigError("tasks: expected a mapping")
    unknown = sorted(set(tasks_raw) - {"construction", "troop_training", "tech_research", "auto_join"})
    if unknown:
        raise ConfigError(f"tasks: unknown key(s) {', '.join(unknown)}")
    cfg = Config(
        adb=_section(AdbConfig, raw.get("adb"), "adb"),
        game=_section(GameConfig, raw.get("game"), "game"),
        safety=_section(SafetyConfig, raw.get("safety"), "safety"),
        scheduling=_section(SchedulingConfig, raw.get("scheduling"), "scheduling"),
        tasks=TasksConfig(
            construction=_section(ConstructionConfig, tasks_raw.get("construction"), "tasks.construction"),
            troop_training=_section(TroopTrainingConfig, tasks_raw.get("troop_training"),
                                    "tasks.troop_training"),
            tech_research=_section(TechResearchConfig, tasks_raw.get("tech_research"),
                                   "tasks.tech_research"),
            auto_join=_section(AutoJoinConfig, tasks_raw.get("auto_join"), "tasks.auto_join"),
        ),
        reconnect=_section(ReconnectConfig, raw.get("reconnect"), "reconnect"),
        paths=_section(PathsConfig, raw.get("paths"), "paths"),
    )
    if root is not None:
        cfg.root = Path(root)
    return cfg


def load_config(path: str | Path) -> Config:
    """Load YAML config; relative paths inside it resolve against the config file's folder."""
    path = Path(path)
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError(f"config file not found: {path}") from None
    except yaml.YAMLError as e:
        raise ConfigError(f"invalid YAML in {path}: {e}") from None
    return config_from_dict(raw, root=path.resolve().parent)
