"""Observers: read facts off the screen, with provenance, for the policy engine.

Every fact that could drive a decision is read twice, by two independent readers (the bot's
RapidOCR and the local glm-ocr model), and is only trusted when both agree. See reader.py.
Nothing here taps anything.
"""
from ksbot.observe.facts import Fact

__all__ = ["Fact"]
