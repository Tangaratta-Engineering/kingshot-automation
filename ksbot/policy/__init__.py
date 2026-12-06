"""F2P policy engine: written rules in policy/f2p.yaml, deterministic Python decisions.

Nothing here taps or reads the screen. Callers hand in facts and get a Verdict; the decision
log (decisionlog.py) records it. See policy/f2p.yaml for the rules and their rationale.
"""
from ksbot.policy.engine import Policy, PolicyError, Verdict, decide, load_policy

__all__ = ["Policy", "PolicyError", "Verdict", "decide", "load_policy"]
