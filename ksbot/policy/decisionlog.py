"""Append-only decision log: one JSON line per decision in logs/decisions.jsonl."""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime
from pathlib import Path


def digest(text: str | None) -> str | None:
    """Short stable hash of an LLM input or output, so the log never holds the text itself."""
    if text is None:
        return None
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


class DecisionLog:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def record(self, now: datetime, request: dict, verdict, *, llm_input: str | None = None,
               llm_output: str | None = None, tap_outcome: str | None = None) -> dict:
        entry = {
            "ts": now.isoformat(),
            "policy_version": verdict.policy_version,
            "action": verdict.action,
            "facts": request.get("facts", {}),
            "rules": list(verdict.rules),
            "verdict": verdict.verdict,
            "reasons": list(verdict.reasons),
            "plan": verdict.plan,
            "llm_input_hash": digest(llm_input),
            "llm_output_hash": digest(llm_output),
            "tap_outcome": tap_outcome,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(entry, sort_keys=True, default=str)
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(line + "\n")
            f.flush()
            os.fsync(f.fileno())
        return entry
