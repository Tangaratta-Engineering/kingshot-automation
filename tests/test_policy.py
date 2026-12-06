"""Policy engine: the scenario files in policy/scenarios plus unit tests for the loader,
the speedup arithmetic and the decision log."""
import json
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

from ksbot.policy import PolicyError, decide, load_policy
from ksbot.policy.decisionlog import DecisionLog, digest
from ksbot.policy.speedups import plan_speedups

ROOT = Path(__file__).resolve().parent.parent
POLICY = ROOT / "policy" / "f2p.yaml"
NOW = datetime(2026, 12, 7, 9, 0, 0, tzinfo=timezone(timedelta(hours=10)))


def _scenarios():
    out = []
    for path in sorted((ROOT / "policy" / "scenarios").glob("*.yaml")):
        for sc in yaml.safe_load(path.read_text(encoding="utf-8")):
            out.append(pytest.param(sc, id=f"{path.stem}: {sc['name']}"))
    return out


@pytest.mark.parametrize("scenario", _scenarios())
def test_scenario(scenario):
    verdict = decide(load_policy(POLICY), scenario["request"], NOW)
    expect = scenario["expect"]
    assert verdict.verdict == expect["verdict"], verdict.reasons
    if "rules" in expect:
        assert list(verdict.rules) == expect["rules"]
    if "plan" in expect:
        assert verdict.plan == expect["plan"]


def test_scenarios_exist_for_every_rule():
    covered = set()
    policy = load_policy(POLICY)
    for param in _scenarios():
        covered |= set(decide(policy, param.values[0]["request"], NOW).rules)
    assert covered >= {"GEM-001", "SPD-001", "SPD-002", "STA-001", "RES-001", "DATA-001", "SEC-001"}


# ---------------------------------------------------------------- loader
def _write(tmp_path, mutate):
    raw = yaml.safe_load(POLICY.read_text(encoding="utf-8"))
    mutate(raw)
    p = tmp_path / "p.yaml"
    p.write_text(yaml.safe_dump(raw), encoding="utf-8")
    return p


def test_shipped_policy_loads():
    p = load_policy(POLICY)
    assert p.version >= 1 and p.param("STA-001", "floor") == 10


@pytest.mark.parametrize("mutate,fragment", [
    (lambda r: r["rules"].pop("GEM-001"), "missing rule GEM-001"),
    (lambda r: r["rules"].__setitem__("XXX-001", {"rationale": "x"}), "unknown rule"),
    (lambda r: r["rules"]["STA-001"].__setitem__("extra", 1), "keys must be exactly"),
    (lambda r: r["rules"]["STA-001"].__setitem__("floor", -1), "floor"),
    (lambda r: r["rules"]["DATA-001"].__setitem__("min_confidence", 1.5), "min_confidence"),
    (lambda r: r["rules"]["GEM-001"].__setitem__("rationale", " "), "rationale"),
    (lambda r: r["rules"]["SPD-002"].__setitem__("sizes_minutes", [0, 5]), "sizes_minutes"),
    (lambda r: r.__setitem__("version", 0), "version"),
    (lambda r: r.__setitem__("surprise", 1), "exactly the keys"),
])
def test_bad_policy_is_refused(tmp_path, mutate, fragment):
    with pytest.raises(PolicyError, match=fragment):
        load_policy(_write(tmp_path, mutate))


def test_missing_policy_file_is_an_error(tmp_path):
    with pytest.raises(PolicyError):
        load_policy(tmp_path / "nope.yaml")


@pytest.mark.parametrize("request_", [None, [], {}, {"action": 5}, {"action": "speedup", "facts": 3},
                                      {"action": "capped_action"}, {"action": "stamina_use",
                                       "facts": {"stamina": {"value": 50, "observed_at": "2026-12-07T08:59:00+10:00",
                                                             "confidence": 1}}, "cost": "x"}])
def test_malformed_requests_deny_and_never_raise(request_):
    assert decide(load_policy(POLICY), request_, NOW).verdict in ("deny", "defer")


# ---------------------------------------------------------------- arithmetic
def _brute(inv, needed):
    best = None
    sizes = sorted(inv)

    def rec(i, total, count):
        nonlocal best
        if i == len(sizes):
            if total >= needed:
                key = (total - needed, count)
                if best is None or key < best:
                    best = key
            return
        for k in range(inv[sizes[i]] + 1):
            rec(i + 1, total + k * sizes[i], count + k)

    rec(0, 0, 0)
    return best


def test_plan_matches_brute_force_on_random_inventories():
    rng = random.Random(7)
    for _ in range(150):
        inv = {s: rng.randint(0, 4) for s in (1, 5, 15, 60, 180, 480) if rng.random() < 0.8}
        needed = rng.randint(1, 900)
        plan = plan_speedups(inv, needed)
        want = _brute(inv, needed)
        if want is None:
            assert plan is None
        else:
            assert (plan.overshoot, plan.count) == want
            assert plan.total - needed == plan.overshoot
            assert all(n <= inv[s] for s, n in plan.items.items())


def test_plan_edge_cases():
    assert plan_speedups({}, 5) is None
    assert plan_speedups({60: 0}, 5) is None
    assert plan_speedups({60: 2}, 0).count == 0
    assert plan_speedups({1: 50000}, 20000).overshoot == 0  # large counts stay fast


# ---------------------------------------------------------------- decision log
def test_decision_log_appends_one_line_per_decision(tmp_path):
    policy = load_policy(POLICY)
    log = DecisionLog(tmp_path / "logs" / "decisions.jsonl")
    request = {"action": "capped_action", "kind": "replenish", "used": 10, "cap": 10, "facts": {}}
    verdict = decide(policy, request, NOW)
    log.record(NOW, request, verdict, llm_input="prompt", llm_output="answer", tap_outcome="skipped")
    log.record(NOW, request, verdict)
    lines = (tmp_path / "logs" / "decisions.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    first = json.loads(lines[0])
    assert first["verdict"] == "deny" and first["rules"] == ["RES-001"]
    assert first["policy_version"] == policy.version
    assert first["llm_input_hash"] == digest("prompt") != digest("answer")
    assert "prompt" not in lines[0]
    assert json.loads(lines[1])["llm_input_hash"] is None


# ---------------------------------------------------------------- hardening (review of PR #11)
def _fact(v, conf=0.99, at="2026-12-07T08:59:00+10:00"):
    return {"value": v, "observed_at": at, "confidence": conf, "source": "t"}


def _stamina(stamina, cost, **fact_kw):
    return {"action": "stamina_use", "cost": cost, "facts": {"stamina": _fact(stamina, **fact_kw)}}


def _speed(inv, needed, window="construction", **kw):
    return {"action": "speedup", "target_category": "construction",
            "facts": {"window": _fact(window), "inventory": _fact(inv, **kw),
                      "minutes_needed": _fact(needed)}}


P = load_policy(POLICY)


@pytest.mark.parametrize("conf", [float("nan"), float("inf"), 5, 1.01, -1, True, "0.99", None])
def test_bad_confidence_never_allows(conf):
    assert decide(P, _stamina(80, 5, conf=conf), NOW).verdict == "defer"


@pytest.mark.parametrize("conf,expected", [(0.9, "allow"), (1, "allow"), (0.8999, "defer")])
def test_confidence_boundaries(conf, expected):
    assert decide(P, _stamina(80, 5, conf=conf), NOW).verdict == expected


def test_age_boundary_is_inclusive_at_the_limit():
    at_limit = (NOW - timedelta(seconds=600)).isoformat()
    over = (NOW - timedelta(seconds=601)).isoformat()
    assert decide(P, _stamina(80, 5, at=at_limit), NOW).verdict == "allow"
    assert decide(P, _stamina(80, 5, at=over), NOW).verdict == "defer"


@pytest.mark.parametrize("stamina,cost", [(20, 10.9), ("80", 5), (80, "5"), (True, 5), (80, True),
                                          (float("nan"), 5), (80, float("inf")), (80, -1),
                                          (float("inf"), 5)])
def test_stamina_numbers_must_be_real_whole_numbers(stamina, cost):
    assert decide(P, _stamina(stamina, cost), NOW).verdict in ("deny", "defer")


def test_whole_floats_are_accepted():
    assert decide(P, _stamina(80.0, 5.0), NOW).verdict == "allow"


@pytest.mark.parametrize("used,cap", [(9.9, 10), (True, 10), (1, True), ("1", 10), (-1, 10), (1, -1),
                                      (float("inf"), 10), (1, float("nan"))])
def test_cap_numbers_must_be_real_whole_numbers(used, cap):
    req = {"action": "capped_action", "kind": "replenish", "used": used, "cap": cap}
    assert decide(P, req, NOW).verdict == "deny"


@pytest.mark.parametrize("action", [[], {}, 5, None, ("a",), 1.5])
def test_unhashable_or_odd_actions_deny_without_raising(action):
    assert decide(P, {"action": action}, NOW).verdict == "deny"


@pytest.mark.parametrize("at", ["0001-01-01T00:00:00", "9999-12-31T23:59:59", "", None, 12345,
                                "2026-13-45"])
def test_extreme_or_odd_timestamps_defer_without_raising(at):
    assert decide(P, _stamina(80, 5, at=at), NOW).verdict == "defer"


@pytest.mark.parametrize("needed", [0, -5, 0.5])
def test_nothing_or_fractional_needed_does_not_allow(needed):
    assert decide(P, _speed({"60": 5}, needed), NOW).verdict in ("hold", "deny")


def test_huge_target_is_denied_quickly():
    import time
    t = time.time()
    v = decide(P, _speed({"480": 100000}, 10_000_000), NOW)
    assert v.verdict == "deny" and time.time() - t < 1


@pytest.mark.parametrize("inv", [{"60": -5}, {"60": True}, {"60": 1.5}, {"60": "x"}, {True: 3},
                                 {"60.9": 2}, {"x": 2}, {"60": float("inf")}])
def test_bad_inventories_never_allow(inv):
    assert decide(P, _speed(inv, 60), NOW).verdict in ("deny", "defer")


@pytest.mark.parametrize("which", ["inventory", "minutes_needed"])
def test_stale_inventory_or_target_defers(which):
    req = _speed({"60": 5}, 60)
    req["facts"][which]["observed_at"] = (NOW - timedelta(hours=1)).isoformat()
    assert decide(P, req, NOW).verdict == "defer"


def test_loader_rejects_duplicates_and_policy_is_read_only(tmp_path):
    with pytest.raises(PolicyError, match="repeat"):
        load_policy(_write(tmp_path, lambda r: r["rules"]["SPD-001"].__setitem__(
            "categories", ["construction", "construction"])))
    with pytest.raises(TypeError):
        P.rules["GEM-001"]["rationale"] = "x"
    with pytest.raises(AttributeError):
        P.param("SPD-001", "categories").append("gathering")


def test_decision_log_survives_nan_and_odd_requests(tmp_path):
    log = DecisionLog(tmp_path / "d.jsonl")
    req = _stamina(float("nan"), 5)
    log.record(NOW, req, decide(P, req, NOW))
    log.record(NOW, "not a dict", decide(P, "not a dict", NOW))
    lines = (tmp_path / "d.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    for line in lines:
        json.loads(line, parse_constant=lambda c: pytest.fail(f"non-strict JSON {c}"))
