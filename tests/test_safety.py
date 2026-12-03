import pytest

from ksbot.model import Target
from ksbot.safety import Budget, canonical_label, deny_reason, stop_requested


def t(name="Upgrade", texts=(), kind="button"):
    return Target(kind, name, (100, 100, 100, 50), 1, tuple(texts))


@pytest.mark.parametrize("text,expected", [
    ("Upgrade", "Upgrade"), ("Upgrade ", "Upgrade"), ("  UPGRADE.", "Upgrade"),
    ("Replenish All", "Replenish All"), ("Replenish AII", "Replenish All"),
    ("replenish-all", "Replenish All"), ("Use", "Use"), ("Enable", "Enable"), ("Restart", "Restart"),
])
def test_canonical_label_maps(text, expected):
    assert canonical_label(text) == expected


@pytest.mark.parametrize("text", [
    "Finish", "Stop", "Buy", "Buy Now", "Speed Up", "Purchase", "Gems", "VIP", "Upgrades",
    "Used", "Uses", "", "Stpo", "Restar",
])
def test_canonical_label_never_maps_others(text):
    assert canonical_label(text) is None


@pytest.mark.parametrize("token", [
    "Finish", "finish now", "Buy", "STOP", "Purchase", "Gems", "gem", "Pay", "Recharge",
    "Top Up", "top-up", "VIP", "Speed Up", "speedup", "$4.99",
    "754", "1,000", "2.5K", "3 M", "99,093",
])
def test_deny_tokens(token):
    assert deny_reason(t(texts=[token])) is not None


@pytest.mark.parametrize("token", ["00:56:30", "1d 02:03:04", "Upgrade", "Lv. 5", "Management"])
def test_allowed_tokens(token):
    assert deny_reason(t(texts=[token])) is None


def test_deny_checks_name_and_nav():
    assert deny_reason(t(name="Finish")) is not None
    assert deny_reason(t(name="queue_arrow", kind="nav", texts=["Speed up"])) is not None


def test_stop_requested(tmp_path):
    f = tmp_path / "STOP"
    assert not stop_requested(f)
    f.write_text("")
    assert stop_requested(f)


def test_budget_cycle_and_hour():
    now = [0.0]
    b = Budget(2, 3, clock=lambda: now[0])
    assert b.can_spend() is None
    b.spend(); b.spend()
    assert b.can_spend() is not None
    b.new_cycle()
    assert b.can_spend() is None
    b.spend()
    b.new_cycle()
    assert "hourly" in b.can_spend()
    now[0] = 3601
    assert b.can_spend() is None


def test_train_is_allowlisted_by_exact_alias_only():
    from ksbot.safety import BUTTON_ALLOWLIST, NAV_TARGETS
    assert "Train" in BUTTON_ALLOWLIST and "world_town_button" in NAV_TARGETS
    assert canonical_label("Train") == "Train" and canonical_label(" train. ") == "Train"


@pytest.mark.parametrize("text", ["Training", "Speedups", "Speed Ups", "Details", "Trains",
                                  "Trian", "Retrain", "Train 220", "Cancel", "-"])
def test_train_neighbours_never_canonicalise(text):
    assert canonical_label(text) is None


@pytest.mark.parametrize("name", ["Speedups", "Finish", "Training"])
def test_deny_or_allowlist_blocks_training_screen_buttons(name):
    from ksbot.safety import BUTTON_ALLOWLIST
    assert name not in BUTTON_ALLOWLIST
    if name != "Training":
        assert deny_reason(t(name)) is not None
