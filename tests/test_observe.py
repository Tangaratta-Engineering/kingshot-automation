"""Observers: HUD facts read twice (RapidOCR + glm-ocr) from real captures, with a fake glm."""
from datetime import datetime, timedelta, timezone
from pathlib import Path

import cv2
import pytest

from ksbot.observe import Fact, hud
from ksbot.observe.facts import CONF_DUAL, CONF_NONE, CONF_SINGLE
from ksbot.observe.glm import GlmReader
from ksbot.observe.reader import dual_read

FIX = Path(__file__).parent / "fixtures" / "hud"
NOW = datetime(2026, 12, 7, 9, 0, 0, tzinfo=timezone(timedelta(hours=10)))
FRAMES = ["city_hud_1456_vip4.png", "city_hud_barracks_menu.png"]


def img(name):
    return cv2.imread(str(FIX / name))


class FakeGlm:
    """Stands in for GlmReader: answers from a list, one per call."""

    def __init__(self, *answers):
        self.answers, self.calls = list(answers), 0

    def read(self, image):
        self.calls += 1
        return self.answers.pop(0) if self.answers else None


# ---------------------------------------------------------------- parsers
@pytest.mark.parametrize("text,want", [("1,456", 1456), ("1456", 1456), ("12.3K", 12300), ("2.5M", 2500000),
                                       (" 1,456 +", 1456), ("", None), ("gems", None), ("+", None)])
def test_parse_gems(text, want):
    assert hud.parse_gems(text) == want


@pytest.mark.parametrize("text,want", [("VIP 4", 4), ("VIP 4 ?", 4), ("V 4 VIP", 4), ("vip12", 12), ("VIP", None),
                                       ("4", None), ("VIP 4 5", None), ("VIP 99", None), ("", None)])
def test_parse_vip(text, want):
    assert hud.parse_vip(text) == want


# ---------------------------------------------------------------- dual read on real frames
@pytest.mark.parametrize("name", FRAMES)
def test_gems_agree_and_are_trusted(name):
    fact = hud.observe_gems(img(name), NOW, FakeGlm("1,456"))
    assert (fact.value, fact.confidence, fact.source) == (1456, CONF_DUAL, "dual_ocr")
    assert fact.trusted and set(fact.readings) == {"rapidocr", "glm-ocr"}


def test_vip_agree():
    fact = hud.observe_vip(img(FRAMES[0]), NOW, FakeGlm("VIP 4"))
    assert fact.value == 4 and fact.trusted


def test_disagreement_gives_no_value():
    fact = hud.observe_gems(img(FRAMES[0]), NOW, FakeGlm("1,466"))
    assert fact.value is None and fact.confidence == CONF_NONE and fact.source == "disagree"
    assert not fact.trusted and fact.readings["glm-ocr"] == "1,466"


def test_glm_down_is_a_single_untrusted_reading():
    fact = hud.observe_gems(img(FRAMES[0]), NOW, FakeGlm())  # no answer
    assert fact.value == 1456 and fact.confidence == CONF_SINGLE and not fact.trusted
    assert hud.observe_gems(img(FRAMES[0]), NOW, None).confidence == CONF_SINGLE  # no glm at all


def test_glm_garbage_leaves_rapidocr_alone_and_untrusted():
    fact = hud.observe_gems(img(FRAMES[0]), NOW, FakeGlm("no digits here"))
    assert fact.value == 1456 and fact.confidence == CONF_SINGLE and fact.source == "rapidocr"


def test_unreadable_when_neither_parses():
    blank = img(FRAMES[0]).copy()
    blank[:] = 90
    fact = hud.observe_gems(blank, NOW, FakeGlm("???"))
    assert fact.value is None and fact.source == "unreadable" and not fact.trusted


def test_parser_errors_never_break_a_read():
    def boom(text):
        raise RuntimeError("bad parser")

    fact = dual_read("x", img(FRAMES[0]), (586, 4, 126, 52), boom, NOW, FakeGlm("1"))
    assert fact.value is None


def test_policy_shape():
    facts = hud.observe_hud(img(FRAMES[0]), NOW, FakeGlm("1,456", "VIP 4"))
    shaped = hud.policy_facts(facts)
    assert set(shaped) == {"gems", "vip"}
    assert set(shaped["gems"]) == {"value", "observed_at", "confidence", "source"}
    assert shaped["gems"]["value"] == 1456 and shaped["gems"]["confidence"] == CONF_DUAL
    assert datetime.fromisoformat(shaped["gems"]["observed_at"]) == NOW


# ---------------------------------------------------------------- the glm client
def test_glm_client_posts_to_localhost_and_returns_text():
    seen = {}

    def transport(url, body, timeout):
        seen.update(url=url, body=body)
        return {"message": {"content": " 1,456 \n"}}

    out = GlmReader(transport=transport).read(img(FRAMES[0])[4:56, 586:712])
    assert out == "1,456"
    assert seen["url"].startswith("http://localhost") and seen["body"]["model"] == "glm-ocr"
    assert seen["body"]["options"]["temperature"] == 0 and seen["body"]["messages"][0]["images"]


@pytest.mark.parametrize("bad", [lambda *a: (_ for _ in ()).throw(OSError("down")),
                                 lambda *a: {"unexpected": 1}, lambda *a: {"message": {"content": "  "}},
                                 lambda *a: {"message": {"content": None}}])
def test_glm_client_failures_are_no_answer(bad):
    assert GlmReader(transport=bad).read(img(FRAMES[0])[4:56, 586:712]) is None


def test_glm_client_refuses_a_remote_url_and_empty_crops():
    with pytest.raises(ValueError):
        GlmReader(url="http://example.com/api/chat")
    assert GlmReader(transport=lambda *a: {"message": {"content": "x"}}).read(img(FRAMES[0])[0:0]) is None
