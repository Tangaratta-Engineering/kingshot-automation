from pathlib import Path

import pytest

from ksbot.config import ConfigError, config_from_dict, load_config

ROOT = Path(__file__).resolve().parent.parent


def test_defaults():
    c = config_from_dict({}, root=Path("X"))
    assert c.adb.serial == "127.0.0.1:5575"
    assert c.game.package == "com.run.tower.defense"
    assert (c.safety.max_taps_per_cycle, c.safety.max_taps_per_hour) == (30, 120)
    assert c.scheduling.wake_jitter_seconds == (20, 90)
    assert c.scheduling.fallback_recheck_minutes == 30
    assert c.tasks.auto_join.expected_full_hours == 8
    assert c.stop_file == Path("X") / "STOP"
    assert c.shots_dir == Path("X") / "logs/shots"


def test_replenish_cap_default_and_override():
    assert config_from_dict({}).tasks.construction.max_replenish_per_day == 10
    c = config_from_dict({"tasks": {"construction": {"max_replenish_per_day": 0}}})
    assert c.tasks.construction.max_replenish_per_day == 0


def test_shipped_config_yml_loads_with_defaults():
    c = load_config(ROOT / "config.yml")
    assert c.root == ROOT
    assert c.adb.path == r"C:\Program Files\BlueStacks_nxt\HD-Adb.exe"
    # The shipped config deliberately differs from the code defaults in one place: troop
    # training is switched on for unattended runs (the code default stays off).
    expected = config_from_dict({"tasks": {"troop_training": {"enabled": True}}}, root=ROOT)
    assert c == expected


def test_override_and_jitter_list_becomes_tuple():
    c = config_from_dict({"scheduling": {"wake_jitter_seconds": [1, 2]}, "tasks": {"auto_join": {"enabled": False}}})
    assert c.scheduling.wake_jitter_seconds == (1, 2)
    assert c.tasks.auto_join.enabled is False
    assert c.tasks.construction.enabled is True


@pytest.mark.parametrize("raw", [
    {"bogus": 1},
    {"adb": {"nope": 1}},
    {"tasks": {"shield": {}}},
    {"tasks": {"construction": {"dry_run": True}}},
    {"dry_run": True},
    {"live": True},
    {"safety": {"max_taps_per_cycle": "30"}},
    {"safety": {"max_taps_per_cycle": True}},
    {"safety": {"max_taps_per_cycle": 0}},
    {"scheduling": {"wake_jitter_seconds": [90, 20]}},
    {"scheduling": {"wake_jitter_seconds": [1]}},
    {"tasks": {"construction": {"enabled": "yes"}}},
    {"adb": "x"},
    {"tasks": {"construction": {"max_replenish_per_day": -1}}},
    {"tasks": {"construction": {"max_replenish_per_day": "5"}}},
])
def test_invalid(raw):
    with pytest.raises(ConfigError):
        config_from_dict(raw)


def test_missing_and_bad_yaml(tmp_path):
    with pytest.raises(ConfigError):
        load_config(tmp_path / "none.yml")
    p = tmp_path / "bad.yml"
    p.write_text("a: [", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(p)


def test_troop_training_defaults_off_and_override():
    t = config_from_dict({}).tasks.troop_training
    assert (t.enabled, t.infantry, t.cavalry, t.archer, t.max_attempts_per_type) == (False, True, True, True, 1)
    c = config_from_dict({"tasks": {"troop_training": {"enabled": True, "cavalry": False,
                                                       "max_attempts_per_type": 2}}})
    assert c.tasks.troop_training.enabled and not c.tasks.troop_training.cavalry
    assert c.tasks.troop_training.max_attempts_per_type == 2


@pytest.mark.parametrize("raw", [
    {"tasks": {"troop_training": {"max_attempts_per_type": 0}}},
    {"tasks": {"troop_training": {"enabled": "yes"}}},
    {"tasks": {"troop_training": {"magic": 1}}},
])
def test_troop_training_invalid(raw):
    with pytest.raises(ConfigError):
        config_from_dict(raw)
