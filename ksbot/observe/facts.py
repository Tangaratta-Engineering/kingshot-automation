"""A fact read off the screen, with where and how well it was read."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

# Confidence levels. The policy's DATA-001 defers below 0.9, so only a dual read can act.
CONF_DUAL = 0.99  # both readers agree
CONF_SINGLE = 0.5  # only one reader answered: shown, never acted on
CONF_NONE = 0.0  # unreadable or the readers disagree


@dataclass(frozen=True)
class Fact:
    name: str
    value: Any  # None when unreadable or in dispute
    observed_at: datetime
    confidence: float
    source: str  # "dual_ocr", "rapidocr", "glm-ocr", "disagree", "unreadable"
    readings: dict = field(default_factory=dict)  # reader name -> raw text it returned

    @property
    def trusted(self) -> bool:
        return self.value is not None and self.confidence >= 0.9

    def for_policy(self) -> dict:
        """The shape policy.engine.decide expects inside request["facts"]."""
        return {"value": self.value, "observed_at": self.observed_at.isoformat(),
                "confidence": self.confidence, "source": self.source}
