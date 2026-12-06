"""The supervisor's alert text: it must make sense to a reader who has not seen the code."""
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("supervisor", ROOT / "supervisor.py")
sup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sup)


def test_planned_stop_says_so_and_how_to_resume():
    msg = sup.describe_exit(0, True, "STOP file present: exiting", "building queue 1 finishes 22:44")
    assert msg.startswith("Planned stop, not a fault") and "on purpose" in msg
    assert "delete the file STOP" in msg and "supervisor.py" in msg
    assert "building queue 1 finishes 22:44" in msg


def test_unplanned_exit_gives_code_last_line_and_restart_steps():
    msg = sup.describe_exit(1, False, "Traceback in runner", "alliance auto-join expires 22:31")
    assert msg.startswith("Unexpected stop") and "exited with code 1" in msg
    assert "Traceback in runner" in msg and "delete the file STOP" in msg


def test_status_line_is_in_plain_words(tmp_path, monkeypatch):
    state = {"queue_end": {"0": "2026-12-06T22:44:47+11:00", "1": "2026-12-06T16:01:59+11:00"},
             "training_end": {"infantry": "2026-12-06T15:22:09+11:00"},
             "research_end": None, "research_idle": True,
             "auto_join_expiry": "2026-12-06T22:31:50+11:00",
             "tasks": {"construction": {"last_result": "ok"}, "tech_research": {"last_result": "skipped"}}}
    f = tmp_path / "state.json"
    f.write_text(json.dumps(state))
    monkeypatch.setattr(sup, "STATE", f)
    line = sup.status_line()
    assert "building queue 1 finishes" in line and "building queue 2 finishes" in line
    assert "infantry training finishes" in line and "no tech research running" in line
    assert "alliance auto-join expires" in line
    assert "construction ok, tech_research skipped" in line


def test_status_line_survives_a_missing_state_file(tmp_path, monkeypatch):
    monkeypatch.setattr(sup, "STATE", tmp_path / "missing.json")
    assert sup.status_line() == "state unreadable"


def test_message_survives_the_ascii_filter_and_fits_the_cap():
    import re
    msg = sup.describe_exit(0, True, "x", "a; b")
    clean = re.sub(r"[^A-Za-z0-9 .,:;()/%+=_-]", " ", msg)
    clean = re.sub(r"\s+", " ", clean).strip()
    assert "delete the file STOP" in clean and len(clean) <= sup.MAX_NOTIFY_CHARS
