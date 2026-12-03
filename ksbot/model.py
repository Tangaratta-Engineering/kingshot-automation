"""Shared data types for ksbot. Changing these affects every module."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

import numpy as np

Box = tuple[int, int, int, int]  # x, y, w, h in native 720x1280 portrait pixels


@dataclass(frozen=True, eq=False)
class Frame:
    image: np.ndarray  # BGR uint8, shape (1280, 720, 3)
    id: int  # increases with every screenshot taken by a device
    taken_at: datetime


@dataclass(frozen=True)
class Target:
    """Something recognised in a specific frame that a task may ask the gate to tap."""

    kind: str  # "button" (labelled game button) or "nav" (navigation arrow/tab/icon)
    name: str  # button: canonical label, e.g. "Upgrade"; nav: an id from safety.NAV_TARGETS
    box: Box  # the tappable body of the element in the frame
    frame_id: int  # Frame.id of the screenshot it was detected in
    texts: tuple[str, ...] = ()  # every OCR token found inside or overlapping the box
    confidence: float = 0.0

    @property
    def center(self) -> tuple[int, int]:
        x, y, w, h = self.box
        return x + w // 2, y + h // 2
