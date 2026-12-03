"""Vision helpers: OCR, template matching, duration parsing, button bodies, gem guard.

Everything here works on a BGR uint8 numpy image (native 720x1280) and never touches the
device. Coordinates are always full-frame pixels.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
from collections import OrderedDict
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Iterable

import cv2
import numpy as np

from .model import Box

TEMPLATE_DIR = Path(__file__).parent / "templates"


# --------------------------------------------------------------------------- OCR


@dataclass(frozen=True)
class OcrToken:
    text: str
    box: Box  # x, y, w, h in full-frame pixels
    score: float

    @property
    def compact(self) -> str:
        """Lower-case text with all whitespace removed (RapidOCR often drops spaces)."""
        return re.sub(r"\s+", "", self.text).lower()

    @property
    def center(self) -> tuple[int, int]:
        x, y, w, h = self.box
        return x + w // 2, y + h // 2


_engine = None
_CACHE_SIZE = 8
_cache: "OrderedDict[tuple, list[OcrToken]]" = OrderedDict()


def _get_engine():
    global _engine
    if _engine is None:
        from rapidocr_onnxruntime import RapidOCR  # slow import/model load: do it lazily

        _engine = RapidOCR()
    return _engine


def _image_key(image: np.ndarray) -> tuple:
    # Content based (not id based): ids get reused after garbage collection. Hashing a
    # 1/4 subsample costs well under a millisecond.
    sample = np.ascontiguousarray(image[::4, ::4])
    return image.shape, hashlib.md5(sample.tobytes()).hexdigest()


def _run_ocr(image: np.ndarray) -> list[OcrToken]:
    result, _ = _get_engine()(image)
    tokens = []
    for points, text, score in result or []:
        xs = [p[0] for p in points]
        ys = [p[1] for p in points]
        x0, y0 = int(min(xs)), int(min(ys))
        text = unicodedata.normalize("NFKC", str(text))  # full-width "（" -> "("
        tokens.append(
            OcrToken(text, (x0, y0, int(max(xs)) - x0, int(max(ys)) - y0), float(score))
        )
    tokens.sort(key=lambda t: (t.box[1], t.box[0]))
    return tokens


def ocr(image: np.ndarray, region: Box | None = None) -> list[OcrToken]:
    """OCR the frame (cached per image content) and optionally keep tokens whose centre
    lies inside `region`. Boxes are always full-frame coordinates."""
    key = _image_key(image)
    tokens = _cache.get(key)
    if tokens is None:
        tokens = _run_ocr(image)
        _cache[key] = tokens
        while len(_cache) > _CACHE_SIZE:
            _cache.popitem(last=False)
    else:
        _cache.move_to_end(key)
    if region is None:
        return list(tokens)
    return [t for t in tokens if _inside(t.center, region)]


def ocr_crop(image: np.ndarray, region: Box) -> list[OcrToken]:
    """OCR only `region` (uncached). Slower than filtering the full-frame result but reads
    stylised text the full-frame pass misses (e.g. a dialog title); full-frame coords."""
    x, y, w, h = _clip_region(image, region)
    if w <= 0 or h <= 0:
        return []
    return [OcrToken(t.text, (t.box[0] + x, t.box[1] + y, t.box[2], t.box[3]), t.score)
            for t in _run_ocr(np.ascontiguousarray(image[y:y + h, x:x + w]))]


def _inside(point: tuple[int, int], box: Box) -> bool:
    x, y, w, h = box
    return x <= point[0] < x + w and y <= point[1] < y + h


def boxes_overlap(a: Box, b: Box) -> bool:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    return ax < bx + bw and bx < ax + aw and ay < by + bh and by < ay + ah


def tokens_in_box(tokens: Iterable[OcrToken], box: Box) -> list[OcrToken]:
    """Tokens inside or overlapping `box`, ordered top-to-bottom then left-to-right."""
    found = [t for t in tokens if boxes_overlap(t.box, box)]
    return sorted(found, key=lambda t: (t.box[1] // 8, t.box[0]))


def find_text(
    tokens: Iterable[OcrToken], pattern: str, region: Box | None = None
) -> list[OcrToken]:
    """Tokens whose text matches the case-insensitive regex `pattern` (re.search).

    The pattern is tried on the raw text and on the whitespace-stripped text, so write
    patterns without spaces ("buildingqueue", "replenishall") to survive OCR dropping
    them. Use ^...$ for whole-token matches.
    """
    rx = re.compile(pattern, re.IGNORECASE)
    out = []
    for t in tokens:
        if region is not None and not _inside(t.center, region):
            continue
        if rx.search(t.text) or rx.search(t.compact):
            out.append(t)
    return out


def line_text(tokens: Iterable[OcrToken], anchor: OcrToken) -> str:
    """Text of every token on the same visual line as `anchor`, left to right."""
    cy = anchor.center[1]
    same = [t for t in tokens if abs(t.center[1] - cy) <= max(8, anchor.box[3] // 2)]
    return " ".join(t.text for t in sorted(same, key=lambda t: t.box[0]))


# ------------------------------------------------------------------- durations

_NUM = r"[0-9Oo]"
_DUR = re.compile(
    rf"(?<![0-9])(?:(?P<d>\d{{1,3}})\s*[dD]\s*)?"
    rf"(?P<a>{_NUM}{{1,3}})(?P<s1>\s*[:.]\s*|\s+)(?P<b>{_NUM}{{2}})"
    rf"(?:(?P<s2>\s*[:.]\s*|\s+)(?P<c>{_NUM}{{2}}))?(?![0-9])"
)


def _digits(s: str) -> int:
    return int(s.replace("O", "0").replace("o", "0"))


def parse_duration(text: str) -> timedelta | None:
    """Parse "02:28:28", "MM:SS", "Idle(00:52:52 Remaining)", "1d 02:03:04", "1d02:03:04".

    Tolerates OCR slips that are unambiguous: spaces or dots as separators in the
    HH MM SS form ("02 28 28") and the letter O for 0. Minutes/seconds must be < 60.
    A two-group MM:SS needs a real colon (a bare "2 10" is not a time). Returns None
    rather than guessing.
    """
    text = unicodedata.normalize("NFKC", text)
    for m in _DUR.finditer(text):
        a, b, c, d = m["a"], m["b"], m["c"], m["d"]
        if c is None:
            if ":" not in m["s1"]:
                continue
            if d is not None:  # "1d 12:30" is neither HH:MM:SS nor MM:SS
                continue
            hours, minutes, seconds = 0, _digits(a), _digits(b)
        else:
            if len(a) < 1:
                continue
            hours, minutes, seconds = _digits(a), _digits(b), _digits(c)
        if d is not None and hours >= 24 and c is not None:
            continue
        if minutes >= 60 or seconds >= 60:
            continue
        if sum(ch.isdigit() for ch in m.group(0)) < 3:  # mostly letters: don't guess
            continue
        return timedelta(days=int(d or 0), hours=hours, minutes=minutes, seconds=seconds)
    return None


_AMOUNT = re.compile(r"^\s*([\d.,]+)\s*([KkMmBb]?)\s*$")


def parse_amount(text: str) -> int | None:
    """"99,093" -> 99093, "9.96M" -> 9960000, "98.88K" -> 98880."""
    m = _AMOUNT.match(unicodedata.normalize("NFKC", text))
    if not m:
        return None
    num, suffix = m.groups()
    mult = {"": 1, "k": 1_000, "m": 1_000_000, "b": 1_000_000_000}[suffix.lower()]
    if suffix:
        num = num.replace(",", "")
    else:
        if "." in num and "," not in num and re.fullmatch(r"\d+\.\d{1,2}", num):
            return None  # "1.50" with no suffix is not a game count: don't guess
        num = num.replace(",", "")
    try:
        return int(round(float(num) * mult))
    except ValueError:
        return None


# ------------------------------------------------------------ template matching

_template_cache: dict[str, np.ndarray] = {}


def load_template(name: str) -> np.ndarray:
    if name not in _template_cache:
        path = TEMPLATE_DIR / f"{name}.png"
        img = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
        if img is None:
            raise FileNotFoundError(f"template {path} not found; run tools/cut_templates.py")
        _template_cache[name] = img
    return _template_cache[name]


def _clip_region(image: np.ndarray, region: Box | None) -> Box:
    ih, iw = image.shape[:2]
    if region is None:
        return 0, 0, iw, ih
    x, y, w, h = region
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(iw, x + w), min(ih, y + h)
    return x0, y0, max(0, x1 - x0), max(0, y1 - y0)


def _score_map(image: np.ndarray, template: str | np.ndarray, region: Box | None):
    tpl = load_template(template) if isinstance(template, str) else template
    if tpl.ndim == 3:
        tpl = cv2.cvtColor(tpl, cv2.COLOR_BGR2GRAY)
    rx, ry, rw, rh = _clip_region(image, region)
    th, tw = tpl.shape
    if rw < tw or rh < th:
        return None, tpl, (rx, ry)
    gray = cv2.cvtColor(image[ry:ry + rh, rx:rx + rw], cv2.COLOR_BGR2GRAY)
    return cv2.matchTemplate(gray, tpl, cv2.TM_CCOEFF_NORMED), tpl, (rx, ry)


def match_template(
    image: np.ndarray, template: str | np.ndarray, region: Box | None, threshold: float
) -> tuple[float, Box] | None:
    """Best grayscale TM_CCOEFF_NORMED match of `template` (a name in ksbot/templates or
    an array) inside `region`. Returns (score, (x, y, w, h)) if score >= threshold.

    Grayscale + normalised correlation ignores brightness/contrast shifts, which is what
    makes the night-time tint (home_panel_closed.png) match like the day capture.
    """
    scores, tpl, (rx, ry) = _score_map(image, template, region)
    if scores is None:
        return None
    _, best, _, loc = cv2.minMaxLoc(scores)
    if best < threshold:
        return None
    return float(best), (rx + loc[0], ry + loc[1], tpl.shape[1], tpl.shape[0])


def match_template_all(
    image: np.ndarray,
    template: str | np.ndarray,
    region: Box | None,
    threshold: float,
    min_distance: int = 20,
) -> list[tuple[float, Box]]:
    """All non-overlapping matches >= threshold (greedy non-maximum suppression),
    sorted top-to-bottom."""
    scores, tpl, (rx, ry) = _score_map(image, template, region)
    if scores is None:
        return []
    ys, xs = np.nonzero(scores >= threshold)
    order = np.argsort(-scores[ys, xs])
    kept: list[tuple[float, Box]] = []
    for i in order:
        x, y = int(xs[i]), int(ys[i])
        if any(abs(x + rx - k[1][0]) < min_distance and abs(y + ry - k[1][1]) < min_distance
               for k in kept):
            continue
        kept.append((float(scores[y, x]), (x + rx, y + ry, tpl.shape[1], tpl.shape[0])))
    return sorted(kept, key=lambda k: (k[1][1], k[1][0]))


# ------------------------------------------------------------ tutorial hand overlay

def find_tutorial_hand(image: np.ndarray, region: Box | None = None) -> Box | None:
    """Box around the game's animated tutorial hand (white glove, gold cuff, black outline),
    or None. The hand animates (it tilts), so no template is used: the gold cuff blob (small,
    nothing like the wide gold Finish button) must sit among many grey shading pixels and black
    outline pixels, which no plain popup has. Thresholds were measured on tests/fixtures."""
    rx, ry, rw, rh = _clip_region(image, region)
    crop = image[ry:ry + rh, rx:rx + rw]
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    h, s, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    gold = ((h >= 15) & (h <= 28) & (s >= 150) & (v >= 190)).astype(np.uint8)
    gold = cv2.morphologyEx(gold, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    grey = ((s <= 35) & (v >= 90) & (v <= 185))
    dark = v <= 45
    n, _, stats, _ = cv2.connectedComponentsWithStats(gold, connectivity=8)
    best: tuple[int, Box] | None = None
    for x, y, w, hh, area in stats[1:]:
        if not (350 <= area <= 2800) or w > 90 or hh > 100:
            continue
        x0, y0 = max(0, x - 70), max(0, y - 30)
        x1, y1 = min(rw, x + w + 70), min(rh, y + hh + 130)
        n_grey = int(grey[y0:y1, x0:x1].sum())
        n_dark = int(dark[y0:y1, x0:x1].sum())
        if n_grey >= 1800 and n_dark >= 600 and (best is None or n_grey > best[0]):
            best = (n_grey, (int(rx + x0), int(ry + y0), int(x1 - x0), int(y1 - y0)))
    return best[1] if best else None


# ----------------------------------------------------------------- button bodies


def _hsv(image: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(image, cv2.COLOR_BGR2HSV)


def _pad(box: Box, px: int, py: int, limit: Box = (0, 0, 720, 1280)) -> Box:
    x, y, w, h = box
    x0, y0 = max(limit[0], x - px), max(limit[1], y - py)
    x1, y1 = min(limit[0] + limit[2], x + w + px), min(limit[1] + limit[3], y + h + py)
    return x0, y0, x1 - x0, y1 - y0


def button_body(image: np.ndarray, seed_box: Box) -> Box:
    """Grow an OCR label box to the button's own body.

    The button colour is the median hue of the saturated pixels inside the seed box (the
    label itself is white/grey so it is ignored). We then take the connected component of
    "same hue, saturated, bright" pixels containing the seed, after filling the seed box
    and closing small gaps (letter outlines, gloss). Neighbouring buttons have another
    hue (grey Stop, orange Finish/Stop, green Use) or sit across a gap, so they cannot
    merge. The search window is limited to +-150 px / +-70 px around the seed and the
    result to 460x130 px; if no button colour is found (grey button) we fall back to the
    seed padded by a few pixels.
    """
    ih, iw = image.shape[:2]
    sx, sy, sw, sh = seed_box
    win = _pad(seed_box, 150, 70, (0, 0, iw, ih))
    wx, wy, ww, wh = win
    hsv = _hsv(image[wy:wy + wh, wx:wx + ww])
    seed_local = (sx - wx, sy - wy, sw, sh)
    lx, ly = max(0, seed_local[0]), max(0, seed_local[1])
    sub = hsv[ly:ly + sh, lx:lx + sw]
    sat = (sub[..., 1] > 90) & (sub[..., 2] > 100)
    if sat.sum() < 15:
        return _pad(seed_box, 10, 8, (0, 0, iw, ih))
    hue = int(np.median(sub[..., 0][sat]))
    dh = np.abs(hsv[..., 0].astype(int) - hue)
    dh = np.minimum(dh, 180 - dh)
    mask = ((dh <= 7) & (hsv[..., 1] > 70) & (hsv[..., 2] > 90)).astype(np.uint8)
    mask[ly:ly + sh, lx:lx + sw] = 1  # the label covers the body: count it as body
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=4)
    cx, cy = lx + sw // 2, ly + sh // 2
    lab = labels[min(cy, wh - 1), min(cx, ww - 1)]
    if lab == 0:
        return _pad(seed_box, 10, 8, (0, 0, iw, ih))
    x, y, w, h, _ = stats[lab]
    w, h = min(w, 460), min(h, 130)
    return int(wx + x), int(wy + y), int(w), int(h)


# -------------------------------------------------------------------- gem guard

# Calibration (tests/fixtures, OpenCV HSV, H in 0..179). Teal UI buttons/arrows (Enable,
# Restart, Auto-Join, queue hex arrows, +/- buttons) are cyan-green: every saturated pixel
# has H 85..94 (histogram: 85: ~7%, 90: ~93%, nothing at 95+). The gem is blue: its
# saturated pixels spread over H 90..114 (HUD gem: 90:220, 95:245, 100:199, 105:77,
# 110:54 px). So "gem blue" = H 96..125, S>=90, V>=120; the HUD gem has ~575 such
# pixels in H>=95 and teal controls have 0. Threshold GEM_MIN_PIXELS=25 sits far from
# both. Orange gem-price buttons ("Finish 754") also carry a gem of this blue, which is
# what the guard sees.
GEM_HUE = (96, 125)
GEM_MIN_SAT, GEM_MIN_VAL = 90, 120
GEM_MIN_PIXELS = 25
GEM_MARGIN = 12
GEM_PLATEAU_PIXELS = 1200  # one flat colour bin this large is background, not a gem icon


def gem_blue_pixels(image: np.ndarray, box: Box, margin: int = GEM_MARGIN) -> int:
    ih, iw = image.shape[:2]
    x, y, w, h = _pad(box, margin, margin, (0, 0, iw, ih))
    if w <= 0 or h <= 0:
        return 0
    hsv = _hsv(image[y:y + h, x:x + w])
    m = (
        (hsv[..., 0] >= GEM_HUE[0])
        & (hsv[..., 0] <= GEM_HUE[1])
        & (hsv[..., 1] >= GEM_MIN_SAT)
        & (hsv[..., 2] >= GEM_MIN_VAL)
    )
    count = int(m.sum())
    if count >= GEM_PLATEAU_PIXELS:
        # A big blue scene background (the blue troop-training screen: H~97 S~106 V~174 with a
        # soft vertical gradient) is not a gem. When one colour bin alone is larger than any
        # gem icon could be, drop that bin and its near neighbours (the gradient). A gem on that
        # background still counts through its own, more saturated, varied pixels; a gem-sized
        # dominant bin never reaches the plateau size, so real gems are never discounted.
        hh = hsv[..., 0].astype(np.int32)
        ss = (hsv[..., 1] >> 4).astype(np.int32)
        vv = (hsv[..., 2] >> 4).astype(np.int32)
        key = (hh * 10000 + ss * 100 + vv)[m]
        values, counts = np.unique(key, return_counts=True)
        if counts.max() >= GEM_PLATEAU_PIXELS:
            top = int(values[counts.argmax()])
            h0, s0, v0 = top // 10000, (top // 100) % 100, top % 100
            near = (np.abs(hh - h0) <= 3) & (np.abs(ss - s0) <= 1) & (np.abs(vv - v0) <= 3)
            count = int((m & ~near).sum())
    return count


def gem_icon_inside_box(image: np.ndarray, box: Box) -> bool:
    """Like gem_icon_in_region but looks only INSIDE the box (no margin).

    Used only for plain, opaque navigation controls (the growth-panel tabs) whose surroundings
    are the moving city scene (water and blue roofs behind them trip the margin check).
    Fail-safe in the same way: an invalid box or any error counts as a gem.
    """
    try:
        x, y, w, h = (int(v) for v in box)
        ih, iw = image.shape[:2]
        if w <= 0 or h <= 0 or x + w <= 0 or y + h <= 0 or x >= iw or y >= ih:
            return True
        return gem_blue_pixels(image, (x, y, w, h), margin=0) >= GEM_MIN_PIXELS
    except Exception:  # noqa: BLE001 - unsure means "gem present"
        return True


def gem_icon_in_region(image: np.ndarray, box: Box) -> bool:
    """True if a gem (blue diamond) is inside `box` or within 12 px of it.

    Fail-safe: an invalid/empty box or one outside the image returns True.
    """
    try:
        x, y, w, h = (int(v) for v in box)
        ih, iw = image.shape[:2]
        if w <= 0 or h <= 0 or x + w <= 0 or y + h <= 0 or x >= iw or y >= ih:
            return True
        return gem_blue_pixels(image, (x, y, w, h)) >= GEM_MIN_PIXELS
    except Exception:  # noqa: BLE001 - unsure means "gem present"
        return True
