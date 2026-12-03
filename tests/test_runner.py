import random
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from ksbot import navigation
from ksbot.__main__ import main
from ksbot.config import config_from_dict
from ksbot.runner import EXIT_OK, EXIT_PREFLIGHT, Runner, compute_wake
from ksbot.state import State
from ksbot.tasks.base import TaskResult

T0 = datetime(2026, 12, 3, 12, 0, 0, tzinfo=timezone(timedelta(hours=10)))
GAME = "com.run.tower.defense"


@pytest.fixture(autouse=True)
def home_stub(monkeypatch):
    """The runner returns home before due tasks; these tests use fakes that cannot be
    identified, so stub it (the real wiring is tested with a real gate further down)."""
    calls = []
    monkeypatch.setattr(navigation, "ensure_home", lambda ctx: calls.append(1))
    return calls


class Clock:
    def __init__(self):
        self.t = T0
        self.sleeps = []
        self.on_sleep = None

    def now(self):
        return self.t

    def sleep(self, s):
        self.sleeps.append(s)
        self.t += timedelta(seconds=s)
        if self.on_sleep:
            self.on_sleep()


class FakeDev:
    def __init__(self, size=(720, 1280), proxy="", fg=GAME):
        self.size, self.proxy, self.fg = size, proxy, fg
        self.shots = 0
        self.last_frame = None

    def connect(self): pass
    def screen_size(self): return self.size
    def http_proxy(self): return self.proxy
    def foreground_package(self): return self.fg

    def screenshot(self):
        self.shots += 1
        return SimpleNamespace(image=None, id=self.shots)


class Gate:
    def __init__(self):
        self.calls = []

    def tap(self, *a, **k): self.calls.append(("tap", a, k))
    def back(self, *a, **k): self.calls.append(("back", a, k))


class Screens:
    def __init__(self, name="HOME"):
        self.name = name
        self.queue = []
        self.aj = SimpleNamespace(state="locked", remaining=None)

    def identify(self, frame): return SimpleNamespace(name=self.name)
    def parse_building_queue(self, frame): return self.queue
    def parse_auto_join(self, frame): return self.aj


class FakeTask:
    def __init__(self, name, due=None, status="ok", result_due=None, raises=None):
        self.name, self.due, self.status, self.result_due, self.raises = name, due, status, result_due, raises
        self.runs = 0

    def next_due(self, state, now): return self.due

    def run(self, ctx):
        self.runs += 1
        if self.raises:
            raise self.raises
        return TaskResult(self.status, self.result_due)


class Budget:
    def __init__(self): self.cycles = 0
    def new_cycle(self): self.cycles += 1


def make(tmp_path, tasks=(), screens=None, dev=None, observe=False, live=False, cfg=None):
    config = config_from_dict(cfg or {}, root=tmp_path)
    clock = Clock()
    gate = None if observe else Gate()
    r = Runner(config, dev or FakeDev(), gate, list(tasks), State(), screens=screens or Screens(),
               budget=Budget(), live=live, observe_only=observe, now=clock.now, sleep=clock.sleep,
               rng=random.Random(1))
    return r, clock, gate, config


# ---- compute_wake -------------------------------------------------------
def cfg(**sch):
    return config_from_dict({"scheduling": sch})


def test_wake_earliest_plus_jitter():
    c = cfg(wake_jitter_seconds=[20, 90])
    due = T0 + timedelta(minutes=10)
    w = compute_wake(T0, [("a", due + timedelta(hours=1)), ("b", due)], c, random.Random(0))
    assert due + timedelta(seconds=20) <= w.at <= due + timedelta(seconds=90)
    assert w.reason.startswith("b/")


def test_wake_capped_at_fallback():
    c = cfg()
    w = compute_wake(T0, [("a", T0 + timedelta(hours=5))], c, random.Random(0))
    assert w.at == T0 + timedelta(minutes=30)
    assert "capped" in w.reason


def test_wake_floored_at_min_sleep():
    c = cfg(min_sleep_seconds=60)
    w = compute_wake(T0, [("a", T0 - timedelta(hours=1))], c, random.Random(0))
    assert w.at == T0 + timedelta(seconds=60)


def test_wake_none_and_empty_use_fallback():
    c = cfg()
    assert compute_wake(T0, [("a", None)], c, random.Random(0)).at == T0 + timedelta(minutes=30)
    assert compute_wake(T0, [], c, random.Random(0)).at == T0 + timedelta(minutes=30)
    w = compute_wake(T0, [("a", None), ("b", T0 + timedelta(minutes=5))], c, random.Random(0))
    assert w.reason.startswith("b/")


# ---- runner -------------------------------------------------------------
def test_dry_run_default_and_task_runs_once_with_once(tmp_path):
    t = FakeTask("construction", due=T0 - timedelta(minutes=1), result_due=T0 + timedelta(hours=1))
    r, clock, gate, config = make(tmp_path, [t])
    assert r.live is False
    assert r.run(once=True) == EXIT_OK
    assert t.runs == 1
    assert r.budget.cycles == 1
    assert clock.sleeps == []  # --once does not sleep
    assert config.state_path.exists()


def test_live_run_persists_task_record(tmp_path):
    t = FakeTask("construction", due=T0 - timedelta(minutes=1), result_due=T0 + timedelta(hours=1))
    r, _, _, config = make(tmp_path, [t], live=True)
    r.run(once=True)
    assert r.state.task("construction").last_result == "ok"
    assert State.load(config.state_path).task("construction").last_result == "ok"


@pytest.mark.parametrize("status", ["dry_run_stopped", "ok", "failed", "aborted"])
def test_dry_run_does_not_persist_task_records_or_postpone_live_run(tmp_path, status):
    t = FakeTask("construction", due=None, status=status)
    r, clock, _, config = make(tmp_path, [t])
    r.run_cycle()
    assert t.runs == 1
    # nothing about the task was written to state or disk
    assert r.state.task("construction").last_run is None
    assert r.state.task("construction").last_result is None
    assert r.state.task("construction").consecutive_failures == 0
    assert State.load(config.state_path).task("construction").last_run is None
    # in-memory: the loop does not repeat immediately ...
    r.run_cycle()
    assert t.runs == 1
    # ... and a later live runner on the same persisted state still runs it at once
    live, _, _, _ = make(tmp_path, [FakeTask("construction", due=None)], live=True)
    live.state = State.load(config.state_path)
    live.run_cycle()
    assert live.tasks[0].runs == 1


def test_not_due_task_is_not_run(tmp_path):
    t = FakeTask("a", due=T0 + timedelta(hours=1))
    r, *_ = make(tmp_path, [t])
    r.run(once=True)
    assert t.runs == 0


def test_unknown_due_runs_first_then_waits_for_fallback(tmp_path):
    t = FakeTask("a", due=None)
    r, clock, *_ = make(tmp_path, [t])
    r.run_cycle()
    assert t.runs == 1
    r.run_cycle()
    assert t.runs == 1
    clock.t += timedelta(minutes=31)
    r.run_cycle()
    assert t.runs == 2


def test_cycle_wake_uses_earliest_result_due(tmp_path):
    a = FakeTask("a", due=T0, result_due=T0 + timedelta(minutes=10))
    b = FakeTask("b", due=T0, result_due=T0 + timedelta(minutes=20))
    r, *_ = make(tmp_path, [a, b])
    w = r.run_cycle()
    assert T0 + timedelta(minutes=10, seconds=20) <= w.at <= T0 + timedelta(minutes=10, seconds=90)
    assert w.reason.startswith("a/")


def test_failed_task_is_not_retried_before_fallback(tmp_path):
    a = FakeTask("a", due=T0 - timedelta(hours=1), status="failed")
    r, *_ = make(tmp_path, [a], live=True)
    w = r.run_cycle()
    assert w.at == T0 + timedelta(minutes=30)
    assert r.state.task("a").consecutive_failures == 1


def test_exception_isolation_and_failure_counts(tmp_path):
    bad = FakeTask("bad", due=T0, raises=RuntimeError("boom"))
    good = FakeTask("good", due=T0)
    r, _, _, config = make(tmp_path, [bad, good], live=True)
    r.run_cycle()
    assert bad.runs == 1 and good.runs == 1
    assert r.state.task("bad").consecutive_failures == 1
    assert r.state.task("good").consecutive_failures == 0
    assert "boom" in r.state.last_error
    r.state.task("bad").last_run = None
    r.run_cycle()
    assert r.state.task("bad").consecutive_failures == 2
    assert State.load(config.state_path).task("bad").consecutive_failures == 2


def test_disconnected_backoff(tmp_path, caplog):
    t = FakeTask("a", due=T0)
    r, clock, _, _ = make(tmp_path, [t], screens=Screens("DISCONNECTED"))
    w = r.run_cycle()
    assert t.runs == 0
    assert w.at == T0 + timedelta(minutes=5)  # first sight: wait reconnect.wait_minutes, no tap
    assert r.state.disconnected_until == w.at and r.state.disconnect_first_seen == T0
    assert "ALERT" in caplog.text
    # still waiting: no screenshot taken
    shots = r.device.shots
    clock.t += timedelta(minutes=2)
    w2 = r.run_cycle()
    assert w2.at == w.at and r.device.shots == shots and t.runs == 0
    # after the backoff, normal again
    r.screens.name = "HOME"
    clock.t = w.at + timedelta(seconds=1)
    r.run_cycle()
    assert t.runs == 1


def test_observe_only_never_touches_gate_or_tasks(tmp_path):
    t = FakeTask("a", due=T0)
    s = Screens("HOME_PANEL_OPEN")
    s.queue = [SimpleNamespace(index=0, state="busy", remaining=timedelta(hours=2), idle_window=None),
               SimpleNamespace(index=1, state="idle", remaining=None, idle_window=timedelta(minutes=53)),
               SimpleNamespace(index=2, state="unknown", remaining=None, idle_window=None)]
    r, clock, gate, _ = make(tmp_path, [t], screens=s, observe=True)
    assert gate is None and r.gate is None
    w = r.run_cycle()
    assert t.runs == 0
    assert r.state.queue_end == {"0": T0 + timedelta(hours=2)}
    assert r.state.queue_idle_expiry == T0 + timedelta(minutes=53)
    assert w.at == T0 + timedelta(minutes=5)
    s.name = "AUTO_JOIN"
    s.aj = SimpleNamespace(state="running", remaining=timedelta(hours=7, minutes=59))
    r.run_cycle()
    assert r.state.auto_join_expiry == T0 + timedelta(hours=7, minutes=59)
    s.aj = SimpleNamespace(state="locked", remaining=None)
    r.run_cycle()
    assert r.state.auto_join_expiry is None


def test_observe_only_real_screens_on_fixtures(tmp_path, fixtures_dir):
    from ksbot import screens
    from ksbot.device import FakeDevice

    dev = FakeDevice([fixtures_dir / "home_panel_open.png", fixtures_dir / "auto_join_running.png"])
    clock = Clock()
    config = config_from_dict({}, root=tmp_path)
    r = Runner(config, dev, None, [], State(), screens=screens, observe_only=True,
               now=clock.now, sleep=clock.sleep, rng=random.Random(1))
    assert r.gate is None
    r.run_cycle()
    assert abs(r.state.queue_end["0"] - (T0 + timedelta(hours=2, minutes=29, seconds=13))) < timedelta(seconds=1)
    assert "1" not in r.state.queue_end
    assert abs(r.state.queue_idle_expiry - (T0 + timedelta(minutes=53, seconds=37))) < timedelta(seconds=1)
    r.run_cycle()
    assert abs(r.state.auto_join_expiry - (T0 + timedelta(hours=7, minutes=59, seconds=48))) < timedelta(seconds=1)
    assert dev.taps == [] and dev.backs == 0


def test_live_and_observe_conflict(tmp_path):
    with pytest.raises(ValueError):
        make(tmp_path, live=True, observe=True)


def test_cli_live_observe_conflict_exits_2(capsys):
    with pytest.raises(SystemExit) as e:
        main(["--live", "--observe-only"])
    assert e.value.code == 2
    assert "cannot be combined" in capsys.readouterr().err


def test_cli_bad_config_exits_2(tmp_path, capsys):
    assert main(["--config", str(tmp_path / "missing.yml")]) == 2


def test_stop_file_exits_loop(tmp_path):
    t = FakeTask("a", due=T0, result_due=T0 + timedelta(hours=1))
    r, clock, _, config = make(tmp_path, [t])
    # STOP appears while sleeping: loop must exit promptly
    clock.on_sleep = lambda: config.stop_file.write_text("")
    assert r.run() == EXIT_OK
    assert t.runs == 1
    assert len(clock.sleeps) == 1 and clock.sleeps[0] <= 5.0


def test_stop_file_present_at_start_runs_nothing(tmp_path):
    t = FakeTask("a", due=T0)
    r, _, _, config = make(tmp_path, [t])
    config.stop_file.write_text("")
    assert r.run() == EXIT_OK
    assert t.runs == 0 and r.device.shots == 0


def test_loop_sleeps_in_chunks_then_runs_again(tmp_path):
    t = FakeTask("a", due=T0, result_due=T0 + timedelta(minutes=2))
    r, clock, _, config = make(tmp_path, [t])
    n = {"c": 0}

    def stop_after():
        n["c"] += 1
        if t.runs >= 2:
            config.stop_file.write_text("")

    clock.on_sleep = stop_after
    t.next_due = lambda state, now: T0 if t.runs == 0 else T0 + timedelta(minutes=2)
    assert r.run() == EXIT_OK
    assert t.runs == 2
    assert max(clock.sleeps) <= 5.0 and len(clock.sleeps) > 10


def test_once_runs_exactly_one_cycle(tmp_path):
    t = FakeTask("a", due=T0)
    r, clock, *_ = make(tmp_path, [t])
    r.run(once=True)
    assert r.budget.cycles == 1 and r.device.shots == 1 and clock.sleeps == []


def test_preflight_proxy_refuses(tmp_path, capsys):
    r, *_ = make(tmp_path, [FakeTask("a")], dev=FakeDev(proxy="127.0.0.1:8888"))
    assert r.run(once=True) == EXIT_PREFLIGHT
    err = capsys.readouterr().err
    assert "settings put global http_proxy :0" in err
    assert r.device.shots == 0


def test_preflight_proxy_cleared_ok_and_bad_size(tmp_path):
    r, *_ = make(tmp_path, dev=FakeDev(proxy=":0"))
    assert r.preflight() == EXIT_OK
    r, *_ = make(tmp_path, dev=FakeDev(size=(1080, 1920)))
    assert r.preflight() == EXIT_PREFLIGHT


def test_wrong_foreground_waits_and_never_acts(tmp_path):
    t = FakeTask("a", due=T0)
    dev = FakeDev(fg="com.android.launcher")
    r, *_ = make(tmp_path, [t], dev=dev)
    assert r.preflight() == EXIT_OK
    w = r.run_cycle()
    assert t.runs == 0 and dev.shots == 0 and w.at > T0


def test_observe_records_troop_training_from_open_panel(tmp_path):
    sc = Screens("HOME_PANEL_OPEN")
    sc.parse_troop_rows = lambda frame: [
        SimpleNamespace(troop="infantry", state="busy", remaining=timedelta(minutes=30)),
        SimpleNamespace(troop="cavalry", state="completed", remaining=None),
        SimpleNamespace(troop="archer", state="busy", remaining=None),
        SimpleNamespace(troop="unknown", state="busy", remaining=timedelta(minutes=1)),
    ]
    r, clock, gate, config = make(tmp_path, screens=sc, observe=True)
    r.state.training_end["cavalry"] = T0 + timedelta(hours=9)  # stale: the row is idle/completed now
    r.run_cycle()
    assert r.state.training_end == {"infantry": T0 + timedelta(minutes=30)}


def test_observe_without_troop_parser_is_fine(tmp_path):
    r, clock, gate, config = make(tmp_path, screens=Screens("HOME_PANEL_OPEN"), observe=True)
    r.run_cycle()
    assert r.state.training_end == {}


# ---- return to the city before due tasks ---------------------------------
import numpy as np  # noqa: E402

from ksbot import device as device_mod  # noqa: E402
from ksbot.device import FakeDevice, TapGate  # noqa: E402
from ksbot.model import Target  # noqa: E402
from ksbot.safety import Budget as RealBudget  # noqa: E402

WORLD = 1  # frame mark of the world map


def _frames(*marks):
    out = []
    for m in marks:
        img = np.zeros((1280, 720, 3), np.uint8)
        img[0, 0, 0] = m
        out.append(img)
    return out


def make_real(tmp_path, monkeypatch, marks, tasks, *, live=True, observe=False, ensure=None):
    """Runner with a real TapGate on a FakeDevice. ensure_home is a small stand-in that taps
    the map's Town button (as navigation.ensure_home will), so this does not depend on screens."""
    monkeypatch.setattr(device_mod, "NAV_TARGETS", device_mod.NAV_TARGETS | {"world_town_button"})
    calls = []

    def fake_ensure_home(ctx):
        calls.append(1)
        frame = ctx.device.screenshot()
        if int(frame.image[0, 0, 0]) == WORLD:
            navigation.tap(ctx, Target("nav", "world_town_button", (600, 1180, 100, 60), frame.id),
                           "return to the city")
        return frame

    monkeypatch.setattr(navigation, "ensure_home", ensure or fake_ensure_home)
    config = config_from_dict({}, root=tmp_path)
    dev = FakeDevice(_frames(*marks), advance_on_tap=True)
    gate = None if observe else TapGate(dev, live=live, stop_file=tmp_path / "STOP",
                                        budget=RealBudget(100, 1000), gem_check=lambda i, b: False,
                                        shots_dir=tmp_path / "shots", rng=random.Random(1))
    clock = Clock()
    sc = Screens("WORLD_MAP" if marks[0] == WORLD else "HOME")
    r = Runner(config, dev, gate, list(tasks), State(), screens=sc, budget=RealBudget(100, 1000),
               live=live, observe_only=observe, now=clock.now, sleep=clock.sleep,
               rng=random.Random(1))
    return r, dev, calls, config


def test_world_map_at_cycle_start_taps_town_once_then_runs_task(tmp_path, monkeypatch):
    t = FakeTask("a", due=T0 - timedelta(minutes=1), result_due=T0 + timedelta(hours=1))
    r, dev, calls, _ = make_real(tmp_path, monkeypatch, [WORLD, 0], [t])
    r.run_cycle()
    assert len(dev.taps) == 1 and 600 <= dev.taps[0][0] <= 700 and 1180 <= dev.taps[0][1] <= 1240
    assert t.runs == 1


def test_already_home_taps_nothing_before_task(tmp_path, monkeypatch):
    t = FakeTask("a", due=T0 - timedelta(minutes=1))
    r, dev, calls, _ = make_real(tmp_path, monkeypatch, [0], [t])
    r.run_cycle()
    assert dev.taps == [] and t.runs == 1 and len(calls) == 1


def test_no_task_due_does_not_touch_the_game(tmp_path, monkeypatch):
    t = FakeTask("a", due=T0 + timedelta(hours=1))
    r, dev, calls, _ = make_real(tmp_path, monkeypatch, [WORLD, 0], [t])
    w = r.run_cycle()
    assert calls == [] and dev.taps == [] and t.runs == 0 and w is not None


def test_dry_run_world_map_sends_nothing_and_wakes_at_fallback(tmp_path, monkeypatch):
    t = FakeTask("a", due=T0 - timedelta(minutes=1))
    r, dev, calls, _ = make_real(tmp_path, monkeypatch, [WORLD, 0], [t], live=False)
    w = r.run_cycle()
    assert dev.taps == [] and t.runs == 0
    assert w.at == T0 + timedelta(minutes=30) and "not home" in w.reason


def test_observe_only_never_returns_home(tmp_path, monkeypatch):
    t = FakeTask("a", due=T0 - timedelta(minutes=1))
    r, dev, calls, _ = make_real(tmp_path, monkeypatch, [WORLD, 0], [t], live=False, observe=True)
    r.run_cycle()
    assert calls == [] and dev.taps == [] and t.runs == 0


def test_two_due_tasks_return_home_before_each(tmp_path, monkeypatch):
    a, b = FakeTask("a", due=T0), FakeTask("b", due=T0)
    r, dev, calls, _ = make_real(tmp_path, monkeypatch, [0], [a, b])
    r.run_cycle()
    assert len(calls) == 2 and a.runs == 1 and b.runs == 1


def test_navigation_error_skips_tasks_and_wakes_at_fallback(tmp_path, monkeypatch):
    def boom(ctx):
        raise navigation.GaveUp("unknown screen, stopping")

    a, b = FakeTask("a", due=T0), FakeTask("b", due=T0)
    r, dev, calls, _ = make_real(tmp_path, monkeypatch, [0], [a, b], ensure=boom)
    w = r.run_cycle()
    assert a.runs == 0 and b.runs == 0
    assert w.at == T0 + timedelta(minutes=30)
    assert r.state.task("a").consecutive_failures == 0  # not the tasks' fault
