"""Reconnect rules for the "logged in on another device" screen (ksbot/reconnect.py).

State-machine tests use an injected clock, a FakeDevice and a stand-in screens module whose
screen is encoded in the pixel value of each frame. The parser tests use the real native capture.
"""
import logging
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from ksbot import screens
from ksbot.config import ConfigError, config_from_dict
from ksbot.device import FakeDevice, TapGate
from ksbot.model import Frame, Target
from ksbot.runner import Runner
from ksbot.safety import NAV_TARGETS, Budget
from ksbot.screens import Screen
from ksbot.state import State
from ksbot.vision import gem_icon_in_region

FIX = Path(__file__).parent / "fixtures"
T0 = datetime(2026, 12, 3, 12, 0, 0, tzinfo=timezone(timedelta(hours=10)))
MIN = timedelta(minutes=1)
BTN = (439, 760, 230, 80)

HOME, DISC, LOADING = 1, 2, 3
MARKS = {HOME: Screen.HOME, DISC: Screen.DISCONNECTED, LOADING: Screen.UNKNOWN}


def frame_of(mark):
    return np.full((1280, 720, 3), mark, np.uint8)


def fake_identify(frame):
    return MARKS[int(frame.image[0, 0, 0])]


def fake_reconnect_target(frame):
    if fake_identify(frame) is not Screen.DISCONNECTED:
        return None
    return Target("nav", "reconnect_button", BTN, frame.id, ("Reconnect",), 1.0)


class Clock:
    def __init__(self, t=T0):
        self.t = t

    def now(self):
        return self.t

    def sleep(self, s):
        self.t += timedelta(seconds=s)


def make(tmp_path, monkeypatch, marks, *, live=True, observe=False, cfg=None):
    monkeypatch.setattr(screens, "identify", fake_identify)
    monkeypatch.setattr(screens, "parse_reconnect_button", fake_reconnect_target, raising=False)
    config = config_from_dict(cfg or {}, root=tmp_path)
    dev = FakeDevice([frame_of(m) for m in marks])
    gate = None if observe else TapGate(
        dev, live=live, stop_file=config.stop_file, budget=Budget(1000, 1000),
        gem_check=lambda img, box: False, shots_dir=tmp_path / "gate", rng=random.Random(3))
    clock = Clock()
    ns = SimpleNamespace(identify=fake_identify, parse_reconnect_button=fake_reconnect_target)
    r = Runner(config, dev, gate, [], State(), screens=ns, budget=Budget(1000, 1000), live=live,
               observe_only=observe, now=clock.now, sleep=clock.sleep, rng=random.Random(1))
    return r, clock, dev, config


def cycle(r, clock, at):
    clock.t = at
    return r.run_cycle()


def shots(config):
    return sorted(p.name for p in config.shots_dir.glob("*DISCONNECTED*"))


def test_first_sight_screenshots_alerts_and_taps_nothing(tmp_path, monkeypatch, caplog):
    r, clock, dev, config = make(tmp_path, monkeypatch, [DISC])
    caplog.set_level(logging.INFO)
    w = cycle(r, clock, T0)
    assert w.at == T0 + 5 * MIN and dev.taps == [] and dev.backs == 0
    assert r.state.disconnect_first_seen == T0
    assert any("first-seen" in n for n in shots(config))
    assert "ALERT" in caplog.text and "not tapping" in caplog.text
    assert State.load(config.state_path).disconnect_first_seen == T0
    # still inside the wait: no screenshot, no tap
    w2 = cycle(r, clock, T0 + 2 * MIN)
    assert w2.at == T0 + 5 * MIN and dev.taps == []


def test_after_the_wait_one_reconnect_tap_then_the_game_loads(tmp_path, monkeypatch, caplog):
    r, clock, dev, config = make(tmp_path, monkeypatch, [DISC, DISC, LOADING, LOADING, HOME])
    caplog.set_level(logging.INFO)
    cycle(r, clock, T0)
    w = cycle(r, clock, T0 + 5 * MIN)
    assert len(dev.taps) == 1 and dev.backs == 0
    x, y, bw, bh = BTN
    assert x <= dev.taps[0][0] <= x + bw and y <= dev.taps[0][1] <= y + bh
    st = r.state
    assert st.last_reconnect_at == T0 + 5 * MIN and st.disconnect_first_seen is None
    assert st.counter("reconnects", (T0 + 5 * MIN).date()) == 1
    assert "Reconnect tapped" in caplog.text and "back in the city" in caplog.text
    assert "ALERT" not in caplog.text.split("Reconnect tapped")[1]
    assert dev.backs == 0 and w.reason == "after reconnect"


def test_loading_screens_are_polled_not_tapped_and_backs_are_bounded(tmp_path, monkeypatch):
    r, clock, dev, config = make(tmp_path, monkeypatch, [DISC, DISC] + [LOADING] * 200)
    cycle(r, clock, T0)
    cycle(r, clock, T0 + 5 * MIN)
    assert len(dev.taps) == 1  # only the Reconnect tap; never a tap on an unknown screen
    assert dev.backs <= 3
    assert (clock.t - (T0 + 5 * MIN)).total_seconds() < 200  # bounded wait (~90 s + Back pauses)


def test_screen_disappearing_by_itself_clears_state(tmp_path, monkeypatch):
    r, clock, dev, config = make(tmp_path, monkeypatch, [DISC, HOME])
    cycle(r, clock, T0)
    assert r.state.disconnect_first_seen is not None
    cycle(r, clock, T0 + 5 * MIN)
    assert r.state.disconnect_first_seen is None and r.state.disconnected_until is None
    assert dev.taps == []


def set_frames(dev, *marks):
    dev._frames = [frame_of(m) for m in marks]
    dev._index = 0


def test_kicked_back_within_window_backs_off_ladder_then_caps(tmp_path, monkeypatch, caplog):
    r, clock, dev, config = make(tmp_path, monkeypatch, [DISC])
    caplog.set_level(logging.INFO)
    cycle(r, clock, T0)                      # first sight
    set_frames(dev, DISC, HOME)              # the post-tap load wait sees HOME
    cycle(r, clock, T0 + 5 * MIN)
    assert len(dev.taps) == 1
    reconnect_at = r.state.last_reconnect_at
    waits, taps = [], 1
    for _ in range(4):
        t = reconnect_at + 2 * MIN           # kicked straight back
        set_frames(dev, DISC)
        w = cycle(r, clock, t)
        waits.append(round((w.at - t) / MIN))
        assert len(dev.taps) == taps         # no tap on a kick
        set_frames(dev, DISC, HOME)          # after the backoff still there: tap directly
        cycle(r, clock, w.at)
        taps += 1
        assert len(dev.taps) == taps
        reconnect_at = r.state.last_reconnect_at
    assert waits == [15, 30, 60, 60]
    assert caplog.text.count("ALERT: kicked straight back") == 4


def test_ladder_resets_after_stable_connection(tmp_path, monkeypatch):
    r, clock, dev, config = make(tmp_path, monkeypatch, [HOME])
    r.state.reconnect_step = 2
    r.state.last_reconnect_at = T0
    cycle(r, clock, T0 + 29 * MIN)
    assert r.state.reconnect_step == 2
    cycle(r, clock, T0 + 31 * MIN)
    assert r.state.reconnect_step == 0


def test_disconnect_after_stable_period_is_a_fresh_episode_not_a_kick(tmp_path, monkeypatch):
    r, clock, dev, config = make(tmp_path, monkeypatch, [DISC])
    r.state.reconnect_step = 2
    r.state.last_reconnect_at = T0
    w = cycle(r, clock, T0 + 40 * MIN)
    assert w.at == T0 + 45 * MIN and r.state.reconnect_step == 0 and dev.taps == []


def test_disconnect_after_kick_window_but_before_stable_waits_the_normal_5(tmp_path, monkeypatch):
    r, clock, dev, config = make(tmp_path, monkeypatch, [DISC])
    r.state.last_reconnect_at = T0
    w = cycle(r, clock, T0 + 10 * MIN)
    assert w.at == T0 + 15 * MIN and dev.taps == []


def test_no_reconnect_file_blocks_the_tap(tmp_path, monkeypatch, caplog):
    r, clock, dev, config = make(tmp_path, monkeypatch, [DISC])
    caplog.set_level(logging.INFO)
    (tmp_path / "NO_RECONNECT").write_text("")
    cycle(r, clock, T0)
    w = cycle(r, clock, T0 + 5 * MIN)
    assert dev.taps == [] and w.at == T0 + 10 * MIN and "NO_RECONNECT" in caplog.text
    assert len(shots(config)) == 1  # screenshot only at first sight
    (tmp_path / "NO_RECONNECT").unlink()
    dev._frames = [frame_of(DISC), frame_of(HOME)]
    dev._index = 0
    cycle(r, clock, T0 + 10 * MIN)
    assert len(dev.taps) == 1


def test_no_reconnect_file_path_is_configurable(tmp_path, monkeypatch):
    r, clock, dev, config = make(tmp_path, monkeypatch, [DISC],
                                 cfg={"reconnect": {"no_reconnect_file": "sub/DONT"}})
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "DONT").write_text("")
    cycle(r, clock, T0)
    cycle(r, clock, T0 + 5 * MIN)
    assert dev.taps == []


def test_max_reconnects_per_day_and_reset_at_midnight(tmp_path, monkeypatch, caplog):
    r, clock, dev, config = make(tmp_path, monkeypatch, [DISC],
                                 cfg={"reconnect": {"max_reconnects_per_day": 1}})
    caplog.set_level(logging.INFO)
    r.state.bump("reconnects", T0.date())
    cycle(r, clock, T0)
    w = cycle(r, clock, T0 + 5 * MIN)
    assert dev.taps == [] and "reconnect limit reached" in caplog.text
    assert w.at == T0 + 5 * MIN + 60 * MIN
    # next local day: the counter is per day, so it is free again
    tomorrow = T0 + timedelta(days=1)
    dev._frames = [frame_of(DISC), frame_of(HOME)]
    dev._index = 0
    cycle(r, clock, tomorrow)
    cycle(r, clock, tomorrow + 5 * MIN)
    assert len(dev.taps) == 1 and r.state.counter("reconnects", tomorrow.date()) == 1


def test_zero_per_day_never_taps(tmp_path, monkeypatch):
    r, clock, dev, config = make(tmp_path, monkeypatch, [DISC],
                                 cfg={"reconnect": {"max_reconnects_per_day": 0}})
    cycle(r, clock, T0)
    cycle(r, clock, T0 + 5 * MIN)
    assert dev.taps == []


def test_dry_run_logs_would_tap_and_taps_nothing(tmp_path, monkeypatch, caplog):
    r, clock, dev, config = make(tmp_path, monkeypatch, [DISC], live=False)
    caplog.set_level(logging.INFO)
    cycle(r, clock, T0)
    w = cycle(r, clock, T0 + 5 * MIN)
    assert dev.taps == [] and "would tap Reconnect" in caplog.text
    assert r.state.last_reconnect_at is None and r.state.counter("reconnects", T0.date()) == 0
    assert w.at == T0 + 10 * MIN


def test_observe_only_never_taps(tmp_path, monkeypatch, caplog):
    r, clock, dev, config = make(tmp_path, monkeypatch, [DISC], observe=True, live=False)
    caplog.set_level(logging.INFO)
    cycle(r, clock, T0)
    w = cycle(r, clock, T0 + 5 * MIN)
    assert dev.taps == [] and dev.backs == 0 and "observe-only" in caplog.text
    assert len(shots(config)) == 1 and w.at == T0 + 10 * MIN


def test_stop_file_still_stops_everything(tmp_path, monkeypatch):
    r, clock, dev, config = make(tmp_path, monkeypatch, [DISC])
    cycle(r, clock, T0)
    config.stop_file.write_text("")
    assert cycle(r, clock, T0 + 5 * MIN) is None and dev.taps == []


def test_missing_button_backs_off_with_an_alert(tmp_path, monkeypatch, caplog):
    r, clock, dev, config = make(tmp_path, monkeypatch, [DISC])
    monkeypatch.setattr(r.screens, "parse_reconnect_button", lambda f: None)
    cycle(r, clock, T0)
    w = cycle(r, clock, T0 + 5 * MIN)
    assert dev.taps == [] and "was not found" in caplog.text
    assert w.at == T0 + 5 * MIN + 60 * MIN


def test_watch_cap_shortens_wake_after_a_reconnect(tmp_path, monkeypatch):
    r, clock, dev, config = make(tmp_path, monkeypatch, [HOME])
    r.state.last_reconnect_at = T0
    long = T0 + 30 * MIN
    assert r.reconnector.watch_cap(T0 + MIN, long) == T0 + MIN + timedelta(seconds=120)
    assert r.reconnector.watch_cap(T0 + 10 * MIN, T0 + 40 * MIN) == T0 + 40 * MIN


# ------------------------------------------------------------ config and state
def test_config_defaults_and_validation(tmp_path):
    c = config_from_dict({}, root=tmp_path).reconnect
    assert (c.wait_minutes, c.kick_window_minutes, c.backoff_minutes, c.stable_minutes,
            c.max_reconnects_per_day, c.no_reconnect_file) == (5, 5, (15, 30, 60), 30, 12, "NO_RECONNECT")
    assert config_from_dict({"reconnect": {"backoff_minutes": [10, 20]}}).reconnect.backoff_minutes == (10, 20)
    for bad in ({"wait_minutes": 0}, {"backoff_minutes": []}, {"backoff_minutes": [0, 5]},
                {"backoff_minutes": "15"}, {"max_reconnects_per_day": -1}, {"bogus": 1},
                {"no_reconnect_file": ""}, {"stable_minutes": "x"}):
        with pytest.raises(ConfigError):
            config_from_dict({"reconnect": bad})


def test_shipped_config_matches_defaults():
    from ksbot.config import load_config

    shipped = load_config(Path(__file__).parent.parent / "config.yml").reconnect
    assert shipped == config_from_dict({}).reconnect


def test_state_round_trip(tmp_path):
    s = State()
    s.disconnect_first_seen, s.last_reconnect_at, s.reconnect_step = T0, T0 + MIN, 2
    s.save(tmp_path / "s.json")
    s2 = State.load(tmp_path / "s.json")
    assert (s2.disconnect_first_seen, s2.last_reconnect_at, s2.reconnect_step) == (T0, T0 + MIN, 2)


# ------------------------------------------------------------ real capture + gate
def native(name, fid=1):
    return Frame(cv2.imread(str(FIX / f"{name}.png")), fid, T0)


def gate_for(tmp_path, image, gem=gem_icon_in_region, live=True):
    dev = FakeDevice([image])
    dev.screenshot()
    gate = TapGate(dev, live=live, stop_file=tmp_path / "STOP", budget=Budget(50, 50),
                   gem_check=gem, shots_dir=tmp_path / "shots", rng=random.Random(5))
    return dev, gate


def test_real_fixture_finds_reconnect_not_contact_us(tmp_path):
    f = native("disconnected_logged_in_elsewhere")
    assert screens.identify(f) is Screen.DISCONNECTED
    t = screens.parse_reconnect_button(f)
    assert t is not None and (t.kind, t.name, t.texts) == ("nav", "reconnect_button", ("Reconnect",))
    x, y, w, h = t.box
    assert 360 <= x and x + w <= 690 and 750 <= y and y + h <= 850  # the right-hand teal button
    assert not (x <= 200 <= x + w)  # ContactUs (centre x ~200) is not inside the box
    assert gem_icon_in_region(f.image, t.box) is False
    for seed in range(20):  # every tap point the gate can pick lies inside the Reconnect button
        dev, gate = gate_for(tmp_path, f.image)
        gate.rng = random.Random(seed)
        t = screens.parse_reconnect_button(dev.last_frame)
        out = gate.tap(t, reason="test")
        assert out.refused is None
        px, py = dev.taps[0]
        assert x <= px <= x + w and y <= py <= y + h and px > 360


def test_reconnect_is_only_found_on_the_disconnected_screen():
    for p in sorted(FIX.glob("*.png")):
        img = cv2.imread(str(p))
        if img is None or img.shape[:2] != (1280, 720) or p.stem == "disconnected_logged_in_elsewhere":
            continue
        assert screens.parse_reconnect_button(Frame(img, 1, T0)) is None, p.name


def test_reconnect_is_hidden_when_the_dialog_message_is_missing():
    img = cv2.imread(str(FIX / "disconnected_logged_in_elsewhere.png")).copy()
    img[580:665, 40:690] = img[560, 60]  # wipe the two message lines
    assert screens.parse_reconnect_button(Frame(img, 1, T0)) is None


def test_gate_refuses_contact_us_and_unlisted_reconnect_forms(tmp_path):
    f = native("disconnected_logged_in_elsewhere")
    dev, gate = gate_for(tmp_path, f.image)
    contact_box = (46, 760, 306, 82)
    for tgt in (Target("button", "ContactUs", contact_box, 1, ("ContactUs",)),
                Target("button", "Contact Us", contact_box, 1, ("Contact Us",)),
                Target("nav", "contact_us", contact_box, 1, ("ContactUs",)),
                Target("nav", "reconnect_button", contact_box, 1, ("ContactUs",)),
                Target("button", "Reconnect", BTN, 1, ("Reconnect",)),
                Target("nav", "reconnect", BTN, 1, ("Reconnect",))):
        assert gate.tap(tgt, reason="test").refused, tgt
    assert dev.taps == []
    assert "reconnect_button" in NAV_TARGETS and not any("contact" in n for n in NAV_TARGETS)


def test_gem_guard_still_applies_to_reconnect(tmp_path):
    f = native("disconnected_logged_in_elsewhere")
    t = screens.parse_reconnect_button(f)
    img = f.image.copy()
    blue = cv2.cvtColor(np.uint8([[[108, 220, 230]]]), cv2.COLOR_HSV2BGR)[0, 0].tolist()
    x, y, w, h = t.box
    cv2.rectangle(img, (x + 20, y + 20), (x + 44, y + 44), blue, -1)
    dev, gate = gate_for(tmp_path, img)
    out = gate.tap(Target("nav", "reconnect_button", t.box, dev.last_frame.id, ("Reconnect",)),
                   reason="test")
    assert out.refused and "gem" in out.refused and dev.taps == []


def test_a_price_or_deny_word_next_to_reconnect_is_refused(tmp_path):
    f = native("disconnected_logged_in_elsewhere")
    dev, gate = gate_for(tmp_path, f.image)
    t = screens.parse_reconnect_button(f)
    for txt in ("Buy", "Speedup", "1,200"):
        bad = Target("nav", "reconnect_button", t.box, t.frame_id, ("Reconnect", txt))
        assert gate.tap(bad, reason="test").refused


# ------------------------------------------------------------------ disconnect seen mid-cycle
def _midcycle(tmp_path, monkeypatch, last_reconnect=None):
    from ksbot import navigation

    r, clock, dev, config = make(tmp_path, monkeypatch, [DISC])
    dev.screenshot()  # the frame the failed ensure_home would have looked at
    clock.t = T0

    def boom(ctx):
        raise navigation.GaveUp("disconnected screen")

    monkeypatch.setattr(navigation, "ensure_home", boom)
    if last_reconnect is not None:
        r.state.last_reconnect_at = last_reconnect
    return r, dev


def test_disconnect_seen_mid_cycle_rechecks_in_5_minutes_not_30(tmp_path, monkeypatch):
    r, dev = _midcycle(tmp_path, monkeypatch)
    w = r._return_home(r._context())
    assert w.at == T0 + 5 * MIN
    assert r.state.disconnect_first_seen == T0 and dev.taps == []


def test_kicked_straight_back_mid_cycle_uses_the_backoff_ladder(tmp_path, monkeypatch):
    r, dev = _midcycle(tmp_path, monkeypatch, last_reconnect=T0 - 2 * MIN)
    w = r._return_home(r._context())
    assert w.at == T0 + 15 * MIN and dev.taps == [] and r.state.reconnect_step == 1
