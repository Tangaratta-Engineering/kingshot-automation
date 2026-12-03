import json
from datetime import date, datetime, timedelta, timezone

from ksbot.state import State

T = datetime(2026, 12, 3, 20, 0, 0, tzinfo=timezone(timedelta(hours=10)))


def make_state():
    s = State()
    s.queue_end["0"] = T + timedelta(hours=2)
    s.queue_idle_expiry = T + timedelta(minutes=53)
    s.auto_join_expiry = T + timedelta(hours=8)
    r = s.task("construction")
    r.last_run, r.last_result, r.consecutive_failures = T, "failed", 2
    s.bump("replenish", date(2026, 12, 3))
    s.disconnected_until = T + timedelta(hours=1)
    s.last_error = "boom"
    return s


def test_round_trip(tmp_path):
    p = tmp_path / "state.json"
    s = make_state()
    s.save(p)
    s2 = State.load(p)
    assert s2.to_dict() == s.to_dict()
    assert s2.queue_end["0"] == T + timedelta(hours=2)
    assert s2.queue_end["0"].tzinfo is not None
    assert s2.counter("replenish", date(2026, 12, 3)) == 1
    assert s2.task("construction").consecutive_failures == 2


def test_atomic_write_leaves_no_temp_and_replaces(tmp_path, monkeypatch):
    p = tmp_path / "state.json"
    make_state().save(p)
    calls = []
    import os
    real = os.replace
    monkeypatch.setattr(os, "replace", lambda a, b: (calls.append((str(a), str(b))), real(a, b))[1])
    make_state().save(p)
    assert calls == [(str(p) + ".tmp", str(p))]
    assert [f.name for f in tmp_path.iterdir()] == ["state.json"]
    json.loads(p.read_text())


def test_missing_gives_fresh(tmp_path):
    assert State.load(tmp_path / "nope.json").to_dict() == State().to_dict()


def test_corrupt_kept_as_bad(tmp_path, caplog):
    p = tmp_path / "state.json"
    p.write_text("{not json", encoding="utf-8")
    s = State.load(p)
    assert s.to_dict() == State().to_dict()
    assert (tmp_path / "state.json.bad").read_text() == "{not json"
    assert not p.exists()
    assert "corrupt" in caplog.text


def test_wrong_shape_is_corrupt(tmp_path):
    p = tmp_path / "state.json"
    p.write_text("[1, 2]", encoding="utf-8")
    State.load(p)
    assert (tmp_path / "state.json.bad").exists()


def test_naive_datetime_becomes_aware():
    s = State.from_dict({"auto_join_expiry": "2026-12-03T10:00:00"})
    assert s.auto_join_expiry.tzinfo is not None


def test_counters_prune():
    s = State()
    s.bump("x", date(2026, 11, 1))
    s.bump("x", date(2026, 12, 3))
    s.prune_counters(date(2026, 12, 3))
    assert list(s.counters) == ["2026-12-03"]


def test_training_fields_round_trip_and_old_state_loads(tmp_path):
    s = State()
    s.training_end["infantry"] = T + timedelta(hours=1)
    s.training_idle = ["archer"]
    s.save(tmp_path / "s.json")
    s2 = State.load(tmp_path / "s.json")
    assert s2.training_end == {"infantry": T + timedelta(hours=1)}
    assert s2.training_idle == ["archer"]
    old = State.from_dict({"queue_end": {}, "tasks": {}})  # a state.json from before training
    assert old.training_end == {} and old.training_idle == []
