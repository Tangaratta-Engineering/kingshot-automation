"""The city HUD: gem balance and VIP level, each read twice."""
from __future__ import annotations

import re
from datetime import datetime

import numpy as np

from ksbot import regions as R
from ksbot.observe.facts import Fact
from ksbot.observe.reader import dual_read
from ksbot.vision import parse_amount


def parse_gems(text: str) -> int | None:
    """The balance as a whole number: '1,456' -> 1456. The cart and plus icons read as noise,
    so only the longest digit group (with separators and a K/M suffix) is taken."""
    groups = re.findall(r"\d[\d,.]*\s?[KkMm]?", text)
    if not groups:
        return None
    best = max(groups, key=len).replace(" ", "")
    return parse_amount(best)


def parse_vip(text: str) -> int | None:
    """'VIP 4' -> 4. Tolerates the badge text coming out reordered or with stray marks
    ('V 4 VIP', 'VIP 4 ?'); needs the word VIP and exactly one number."""
    if "vip" not in re.sub(r"\s+", "", text).lower():
        return None
    numbers = set(re.findall(r"\d{1,2}", text))
    if len(numbers) != 1:
        return None
    level = int(numbers.pop())
    return level if 0 <= level <= 20 else None


def observe_gems(image: np.ndarray, now: datetime, glm=None) -> Fact:
    return dual_read("gems", image, R.HUD_GEM, parse_gems, now, glm)


def observe_vip(image: np.ndarray, now: datetime, glm=None) -> Fact:
    return dual_read("vip", image, R.HUD_VIP, parse_vip, now, glm)


def observe_hud(image: np.ndarray, now: datetime, glm=None) -> dict[str, Fact]:
    """Facts from a plain city frame (the HUD is not present on every screen)."""
    return {"gems": observe_gems(image, now, glm), "vip": observe_vip(image, now, glm)}


def policy_facts(facts: dict[str, Fact]) -> dict:
    return {name: f.for_policy() for name, f in facts.items()}
