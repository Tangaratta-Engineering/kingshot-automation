"""glm-ocr through the local Ollama server. Localhost only; any failure reads as "no answer"."""
from __future__ import annotations

import base64
import json
import logging
import urllib.request
from typing import Callable

import cv2
import numpy as np

log = logging.getLogger("ksbot.observe.glm")
URL = "http://localhost:11434/api/chat"
MODEL = "glm-ocr"
PROMPT = "Text Recognition:"
UPSCALE = 3  # small HUD crops read far better enlarged


def _post(url: str, body: dict, timeout: float) -> dict:
    req = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - fixed localhost URL
        return json.loads(resp.read().decode("utf-8"))


class GlmReader:
    """read(image) -> the text glm-ocr sees in the crop, or None if it could not answer."""

    def __init__(self, url: str = URL, model: str = MODEL, timeout: float = 20.0,
                 transport: Callable[[str, dict, float], dict] = _post) -> None:
        if not url.startswith(("http://localhost", "http://127.0.0.1")):
            raise ValueError("glm-ocr is only ever called on this machine")
        self.url, self.model, self.timeout, self._transport = url, model, timeout, transport

    def read(self, image: np.ndarray) -> str | None:
        if image is None or image.size == 0:
            return None
        big = cv2.resize(image, None, fx=UPSCALE, fy=UPSCALE, interpolation=cv2.INTER_CUBIC)
        ok, buf = cv2.imencode(".png", big)
        if not ok:
            return None
        body = {"model": self.model, "stream": False, "options": {"temperature": 0},
                "messages": [{"role": "user", "content": PROMPT,
                              "images": [base64.b64encode(buf.tobytes()).decode()]}]}
        try:
            data = self._transport(self.url, body, self.timeout)
            text = data["message"]["content"]
        except Exception as e:  # noqa: BLE001 - Ollama down, timeout, odd reply: no answer
            log.warning("glm-ocr gave no answer: %s", e)
            return None
        return text.strip() if isinstance(text, str) and text.strip() else None
