"""Dual reading: a value is trusted only when two independent readers agree on it."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Callable

import numpy as np

from ksbot.model import Box
from ksbot.observe.facts import CONF_DUAL, CONF_NONE, CONF_SINGLE, Fact
from ksbot.vision import ocr_crop

Parser = Callable[[str], Any]  # text -> value, or None when it does not parse


def crop(image: np.ndarray, region: Box, pad: int = 4) -> np.ndarray:
    x, y, w, h = region
    h_img, w_img = image.shape[:2]
    return image[max(0, y - pad):min(h_img, y + h + pad), max(0, x - pad):min(w_img, x + w + pad)]


def rapid_text(image: np.ndarray, region: Box) -> str:
    """RapidOCR on the region, left-to-right, joined by spaces."""
    tokens = sorted(ocr_crop(image, region), key=lambda t: (t.center[1] // 20, t.box[0]))
    return " ".join(t.text for t in tokens)


def dual_read(name: str, image: np.ndarray, region: Box, parse: Parser, now: datetime, glm,
              ) -> Fact:
    """Read `region` with RapidOCR and (if given) glm-ocr and compare the parsed values.

    Both parse and agree -> trusted. Only one parses -> a low-confidence reading that policy
    DATA-001 will not act on. Both parse but differ, or neither does -> no value at all."""
    readings = {"rapidocr": rapid_text(image, region)}
    if glm is not None:
        glm_text = glm.read(crop(image, region))
        if glm_text is not None:
            readings["glm-ocr"] = glm_text
    values = {}
    for reader, text in readings.items():
        try:
            v = parse(text)
        except Exception:  # noqa: BLE001 - a parser must never break a read
            v = None
        if v is not None:
            values[reader] = v
    if len(values) == 2:
        a, b = values.values()
        if a == b:
            return Fact(name, a, now, CONF_DUAL, "dual_ocr", readings)
        return Fact(name, None, now, CONF_NONE, "disagree", readings)
    if len(values) == 1:
        (reader, v), = values.items()
        return Fact(name, v, now, CONF_SINGLE, reader, readings)
    return Fact(name, None, now, CONF_NONE, "unreadable", readings)
