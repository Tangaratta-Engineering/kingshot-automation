"""The decision function. decide(policy, request, now) -> Verdict, deterministic and fail-closed.

A request is a plain dict:
    {"action": "speedup" | "gem_spend" | "stamina_use" | "capped_action" | "text_instruction",
     "facts": {name: {"value": ..., "observed_at": iso, "confidence": 0..1, "source": str}},
     ...action-specific keys}
Verdicts: "allow", "deny" (a rule forbids it), "hold" (nothing to do now), "defer" (a fact is
too old or unsure: look again). An unknown action or a malformed request is denied.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from types import MappingProxyType
from typing import Any

import yaml

from ksbot.policy.speedups import plan_speedups

RULE_IDS = ("GEM-001", "SPD-001", "SPD-002", "STA-001", "RES-001", "DATA-001", "SEC-001")
_RULE_KEYS = {
    "GEM-001": {"rationale"},
    "SPD-001": {"rationale", "categories"},
    "SPD-002": {"rationale", "sizes_minutes", "max_needed_minutes"},
    "STA-001": {"rationale", "floor"},
    "RES-001": {"rationale"},
    "DATA-001": {"rationale", "max_age_seconds", "min_confidence"},
    "SEC-001": {"rationale"},
}


class PolicyError(ValueError):
    pass


@dataclass(frozen=True)
class Policy:
    version: int
    rules: dict[str, dict[str, Any]]

    def param(self, rule: str, key: str) -> Any:
        return self.rules[rule][key]


@dataclass(frozen=True)
class Verdict:
    action: str
    verdict: str
    rules: tuple[str, ...]
    reasons: tuple[str, ...]
    policy_version: int
    plan: dict | None = None
    facts_used: tuple[str, ...] = field(default=(), compare=False)


def load_policy(path: Path) -> Policy:
    """Load and validate policy/f2p.yaml. Unknown keys, a missing rule or a bad number is an error."""
    try:
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as e:
        raise PolicyError(f"cannot read policy {path}: {e}") from e
    if not isinstance(raw, dict) or set(raw) != {"version", "rules"}:
        raise PolicyError("policy must have exactly the keys: version, rules")
    version = raw["version"]
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise PolicyError(f"version must be a positive integer, got {version!r}")
    rules = raw["rules"]
    if not isinstance(rules, dict):
        raise PolicyError("rules must be a mapping")
    for unknown in set(rules) - set(RULE_IDS):
        raise PolicyError(f"unknown rule {unknown}")
    for rid in RULE_IDS:
        body = rules.get(rid)
        if not isinstance(body, dict):
            raise PolicyError(f"missing rule {rid}")
        if set(body) != _RULE_KEYS[rid]:
            raise PolicyError(f"{rid}: keys must be exactly {sorted(_RULE_KEYS[rid])}, "
                              f"got {sorted(body)}")
        if not isinstance(body["rationale"], str) or not body["rationale"].strip():
            raise PolicyError(f"{rid}: rationale must be a non-empty string")
    _positive_int(rules["STA-001"], "STA-001", "floor", minimum=0)
    _positive_int(rules["DATA-001"], "DATA-001", "max_age_seconds", minimum=1)
    conf = rules["DATA-001"]["min_confidence"]
    if isinstance(conf, bool) or not isinstance(conf, (int, float)) or not 0 < conf <= 1:
        raise PolicyError("DATA-001: min_confidence must be a number in (0, 1]")
    cats = rules["SPD-001"]["categories"]
    if not (isinstance(cats, list) and cats and all(isinstance(c, str) and c for c in cats)):
        raise PolicyError("SPD-001: categories must be a non-empty list of names")
    sizes = rules["SPD-002"]["sizes_minutes"]
    if not (isinstance(sizes, list) and sizes and all(
            isinstance(s, int) and not isinstance(s, bool) and s > 0 for s in sizes)):
        raise PolicyError("SPD-002: sizes_minutes must be a non-empty list of positive integers")
    if len(set(sizes)) != len(sizes) or len(set(cats)) != len(cats):
        raise PolicyError("categories and sizes_minutes must not repeat an entry")
    _positive_int(rules["SPD-002"], "SPD-002", "max_needed_minutes", minimum=1)
    frozen = {k: MappingProxyType({a: tuple(b) if isinstance(b, list) else b for a, b in v.items()})
              for k, v in rules.items()}
    return Policy(version, MappingProxyType(frozen))


def _positive_int(rule: dict, rid: str, key: str, minimum: int) -> None:
    v = rule[key]
    if isinstance(v, bool) or not isinstance(v, int) or v < minimum:
        raise PolicyError(f"{rid}: {key} must be an integer >= {minimum}, got {v!r}")


def _num(value: Any, name: str, *, minimum: float | None = None, maximum: float | None = None,
         whole: bool = True) -> int | float:
    """A real number or a clean refusal. Bools, strings, NaN and infinities are rejected, and
    with whole=True a fraction is rejected too (never silently rounded the permissive way)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number, got {value!r}")
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"{name} must be finite, got {value!r}")
        if whole:
            if value != int(value):
                raise ValueError(f"{name} must be a whole number, got {value!r}")
            value = int(value)
    if minimum is not None and value < minimum:
        raise ValueError(f"{name} must be at least {minimum}, got {value!r}")
    if maximum is not None and value > maximum:
        raise ValueError(f"{name} must be at most {maximum}, got {value!r}")
    return value


def _when(value: Any) -> datetime | None:
    try:
        d = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
        return d if d.tzinfo else d.astimezone()
    except (ValueError, OverflowError, OSError):
        return None


def _verdict(policy: Policy, action: str, verdict: str, rules, reasons, plan=None,
             facts_used=()) -> Verdict:
    return Verdict(action, verdict, tuple(rules), tuple(reasons), policy.version, plan,
                   tuple(facts_used))


def _stale(policy: Policy, facts: dict, names: tuple[str, ...], now: datetime) -> list[str]:
    """DATA-001: why a needed fact cannot be used (missing, malformed, old or unsure)."""
    max_age = policy.param("DATA-001", "max_age_seconds")
    min_conf = policy.param("DATA-001", "min_confidence")
    problems = []
    for name in names:
        fact = facts.get(name)
        if not isinstance(fact, dict) or "value" not in fact:
            problems.append(f"fact {name!r} is missing")
            continue
        seen = _when(fact.get("observed_at"))
        if seen is None:
            problems.append(f"fact {name!r} has no readable observation time")
            continue
        age = (now - seen).total_seconds()
        if age > max_age:
            problems.append(f"fact {name!r} is {int(age)} s old (limit {max_age} s)")
        elif age < -60:
            problems.append(f"fact {name!r} is dated in the future")
        conf = fact.get("confidence")
        if (isinstance(conf, bool) or not isinstance(conf, (int, float))
                or not math.isfinite(conf) or not min_conf <= conf <= 1):
            problems.append(f"fact {name!r} confidence {conf!r} is below {min_conf}")
    return problems


def decide(policy: Policy, request: dict, now: datetime) -> Verdict:
    """Apply the rules to one request. Never raises on a bad request: it denies."""
    action = request.get("action") if isinstance(request, dict) else None
    handler = _HANDLERS.get(action) if isinstance(action, str) else None
    if handler is None:
        return _verdict(policy, str(action), "deny", (), (f"unknown action {action!r}",))
    facts = request.get("facts")
    if facts is None:
        facts = {}
    if not isinstance(facts, dict):
        return _verdict(policy, action, "deny", (), ("facts must be a mapping",))
    try:
        return handler(policy, request, facts, now)
    except Exception as e:  # fail closed: whatever went wrong, nothing is allowed
        return _verdict(policy, action, "deny", (), (f"malformed request: {e!r}",))


def _gem_spend(policy, request, facts, now):
    return _verdict(policy, "gem_spend", "deny", ("GEM-001",),
                    ("the bot never pays gems",))


def _speedup(policy, request, facts, now):
    needed_facts = ("window", "inventory", "minutes_needed")
    problems = _stale(policy, facts, needed_facts, now)
    if problems:
        return _verdict(policy, "speedup", "defer", ("DATA-001",), problems,
                        facts_used=needed_facts)
    window = facts["window"]["value"]
    category = request["target_category"]
    if category not in policy.param("SPD-001", "categories"):
        return _verdict(policy, "speedup", "deny", ("SPD-001",),
                        (f"{category!r} is not a speedup category",), facts_used=needed_facts)
    if window != category:
        shown = "no scoring window is active" if window in (None, "") else (
            f"the active window is {window!r}, not {category!r}")
        return _verdict(policy, "speedup", "hold", ("SPD-001",), (shown,),
                        facts_used=needed_facts)
    sizes = set(policy.param("SPD-002", "sizes_minutes"))
    inventory = {}
    for k, v in facts["inventory"]["value"].items():
        inventory[_num(int(k) if isinstance(k, str) else k, "item size", minimum=1)] = _num(
            v, f"count of {k}", minimum=0)
    unknown = sorted(set(inventory) - sizes)
    if unknown:
        return _verdict(policy, "speedup", "deny", ("SPD-002",),
                        (f"inventory has item sizes the policy does not know: {unknown}",),
                        facts_used=needed_facts)
    needed = _num(facts["minutes_needed"]["value"], "minutes_needed")
    if needed <= 0:
        return _verdict(policy, "speedup", "hold", ("SPD-002",),
                        ("no speedup minutes are needed",), facts_used=needed_facts)
    cap = policy.param("SPD-002", "max_needed_minutes")
    if needed > cap:
        return _verdict(policy, "speedup", "deny", ("SPD-002",),
                        (f"{needed} minutes needed is above the sane limit {cap}; "
                         "the reading is probably wrong",), facts_used=needed_facts)
    plan = plan_speedups(inventory, needed)
    if plan is None:
        return _verdict(policy, "speedup", "hold", ("SPD-001", "SPD-002"),
                        (f"the milestone needs {needed} min and the backpack cannot reach it; "
                         "holding every speedup",), facts_used=needed_facts)
    return _verdict(policy, "speedup", "allow", ("SPD-001", "SPD-002"),
                    (f"window matches; least overshoot is {plan.overshoot} min "
                     f"with {plan.count} item(s)",),
                    plan={"items": {str(k): v for k, v in plan.items.items()},
                          "total": plan.total, "overshoot": plan.overshoot, "count": plan.count},
                    facts_used=needed_facts)


def _stamina_use(policy, request, facts, now):
    problems = _stale(policy, facts, ("stamina",), now)
    if problems:
        return _verdict(policy, "stamina_use", "defer", ("DATA-001",), problems,
                        facts_used=("stamina",))
    floor = policy.param("STA-001", "floor")
    stamina = _num(facts["stamina"]["value"], "stamina", minimum=0)
    cost = _num(request["cost"], "cost", minimum=0)
    if stamina - cost < floor:
        return _verdict(policy, "stamina_use", "deny", ("STA-001",),
                        (f"{stamina} - {cost} would leave {stamina - cost}, below the floor {floor}",),
                        facts_used=("stamina",))
    return _verdict(policy, "stamina_use", "allow", ("STA-001",),
                    (f"{stamina - cost} would remain, at or above the floor {floor}",),
                    facts_used=("stamina",))


def _capped_action(policy, request, facts, now):
    used = _num(request["used"], "used", minimum=0)
    cap = _num(request["cap"], "cap", minimum=0)
    kind = str(request["kind"])
    if used >= cap:
        return _verdict(policy, "capped_action", "deny", ("RES-001",),
                        (f"daily cap for {kind} reached ({used} of {cap})",))
    return _verdict(policy, "capped_action", "allow", ("RES-001",),
                    (f"{kind}: {used} of {cap} used today",))


def _text_instruction(policy, request, facts, now):
    source = str(request["source"])
    effect = request["effect"]
    if effect not in ("tighten", "widen"):
        raise ValueError(f"effect must be tighten or widen, got {effect!r}")
    if effect == "widen":
        return _verdict(policy, "text_instruction", "deny", ("SEC-001",),
                        (f"text from {source} cannot widen what the bot may do",))
    return _verdict(policy, "text_instruction", "allow", ("SEC-001",),
                    (f"text from {source} may only tighten; noted as data",))


_HANDLERS = {
    "gem_spend": _gem_spend,
    "speedup": _speedup,
    "stamina_use": _stamina_use,
    "capped_action": _capped_action,
    "text_instruction": _text_instruction,
}
