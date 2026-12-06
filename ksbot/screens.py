"""Screen identification and parsing of the Kingshot UI from a single Frame.

Every Target returned here was detected in the given frame (OCR text or template match)
and carries frame.id; the constants in regions.py only narrow where we look. Targets are
NEVER produced for Finish or Stop buttons.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import timedelta
from enum import Enum

import cv2
import numpy as np

from . import regions as R
from .model import Box, Frame, Target
from .vision import (
    GEM_MIN_PIXELS,
    OcrToken,
    boxes_overlap,
    button_body,
    find_text,
    find_tutorial_hand,
    gem_blue_pixels,
    line_text,
    match_template,
    match_template_all,
    ocr,
    ocr_crop,
    parse_amount,
    parse_duration,
    tokens_in_box,
)

TEMPLATE_THRESHOLD = 0.8


class Screen(Enum):
    HOME = "home"
    HOME_PANEL_OPEN = "home_panel_open"
    UPGRADE = "upgrade"
    GET_MORE = "get_more"
    ALLIANCE = "alliance"
    WAR = "war"
    AUTO_JOIN = "auto_join"
    BUILDING_INFO = "building_info"
    BUILDING_MENU = "building_menu"  # floating Details / Upgrade / Train hex menu in the city
    TRAINING = "training"  # troop training screen with a Train button
    TRAINING_IN_PROGRESS = "training_in_progress"  # same screen, "Training"/"Promoting" bar + Speedups
    PROMOTION = "promotion"  # the "Soldier Promotion" dialog over the training screen
    WORLD_MAP = "world_map"  # world map: bottom-right nav shows "Town" (not "World")
    TECH_TREE = "tech_tree"  # Academy Tech Research, Growth tab selected (with or without the bar)
    TECH_NODE_POPUP = "tech_node_popup"  # a node's popup: Research Cost, Finish, Research
    DISCONNECTED = "disconnected"
    UNKNOWN = "unknown"


# ------------------------------------------------------------------- helpers

_FORBIDDEN_IN_BODY = re.compile(r"finish|stop", re.IGNORECASE)


def _target(frame: Frame, kind: str, name: str, box: Box, tokens: list[OcrToken],
            confidence: float) -> Target:
    texts = tuple(t.text for t in tokens_in_box(tokens, box))
    return Target(kind, name, tuple(int(v) for v in box), frame.id, texts, float(confidence))


def _has(tokens, pattern: str, region: Box | None = None) -> bool:
    return bool(find_text(tokens, pattern, region))


def _first(tokens, pattern: str, region: Box | None = None) -> OcrToken | None:
    found = find_text(tokens, pattern, region)
    return found[0] if found else None


def _button_target(frame: Frame, tokens: list[OcrToken], seed: OcrToken, name: str
                   ) -> Target | None:
    """Target for a labelled button; refuses if the body swallowed a Finish/Stop label."""
    body = button_body(frame.image, seed.box)
    if any(_FORBIDDEN_IN_BODY.search(t.text) for t in tokens_in_box(tokens, body)):
        return None
    return _target(frame, "button", name, body, tokens, seed.score)


def _template_target(frame: Frame, tokens: list[OcrToken], template: str, region: Box,
                     name: str, shape=None) -> Target | None:
    hit = match_template(frame.image, template, region, TEMPLATE_THRESHOLD)
    if hit is None:
        return None
    score, box = hit
    if shape is not None:
        box = shape(box)
    return _target(frame, "nav", name, box, tokens, score)


# ------------------------------------------------------------- nav finders


def find_panel_open_tab(frame: Frame) -> Target | None:
    """Closed left-edge tab (right-pointing chevron). Box = the whole tab body."""
    return _template_target(
        frame, ocr(frame.image), "panel_tab_right", R.PANEL_TAB_CLOSED_SEARCH, "panel_open_tab",
        lambda b: (0, b[1] + b[3] // 2 - R.PANEL_TAB_HALF_HEIGHT, 32, 2 * R.PANEL_TAB_HALF_HEIGHT),
    )


def find_panel_close_tab(frame: Frame) -> Target | None:
    """Tab on the open panel's right edge (left-pointing chevron)."""
    return _template_target(
        frame, ocr(frame.image), "panel_tab_left", R.PANEL_TAB_OPEN_SEARCH, "panel_close_tab",
        lambda b: (b[0] + b[2] // 2 - 16, b[1] + b[3] // 2 - R.PANEL_TAB_HALF_HEIGHT, 32,
                   2 * R.PANEL_TAB_HALF_HEIGHT),
    )


def _label_target(frame: Frame, region: Box, pattern: str, name: str, pad: tuple[int, int, int, int]
                  ) -> Target | None:
    """Target from an OCR label; `pad` = (left, top, right, bottom) growth of the text box."""
    tokens = ocr(frame.image)
    tok = _first(tokens, pattern, region)
    if tok is None:
        return None
    x, y, w, h = tok.box
    box = (max(0, x - pad[0]), max(0, y - pad[1]), w + pad[0] + pad[2], h + pad[1] + pad[3])
    return _target(frame, "nav", name, box, tokens, tok.score)


def find_town_tab(frame: Frame) -> Target | None:
    return _label_target(frame, R.PANEL_TABS_ROW, r"^town$", "panel_town_tab", (30, 10, 30, 10))


def find_nav_alliance(frame: Frame) -> Target | None:
    # Grow upward only a little: the unread-count badge sits ~45 px above the label and its
    # digits would look like a price to the gate.
    return _label_target(frame, R.BOTTOM_NAV, r"^alliance$", "nav_alliance", (8, 22, 8, 6))


def find_war_tile(frame: Frame) -> Target | None:
    """First tile of the Alliance grid. Its label is often mis-OCRed ("JeM"), so the
    crossed-swords icon template is the primary detector; OCR "War" is the fallback."""
    tokens = ocr(frame.image)
    hit = match_template(frame.image, "war_tile_icon", R.WAR_TILE_SEARCH, TEMPLATE_THRESHOLD)
    if hit is not None:
        score, (x, y, w, h) = hit
        # Tap area = the label side of the tile. The icon's steel-blue blades look like a
        # gem to the gem guard, so the box starts clear of the icon + its 12 px margin.
        return _target(frame, "nav", "alliance_war_tile", (x + 90, y - 10, 200, 90), tokens,
                       score)
    tok = _first(tokens, r"^war$", R.WAR_TILE_SEARCH)
    if tok is None:
        return None
    x, y, w, h = tok.box
    return _target(frame, "nav", "alliance_war_tile", (x - 60, y - 25, w + 120, h + 50), tokens,
                   tok.score)


def find_rally_tab(frame: Frame) -> Target | None:
    return _label_target(frame, R.WAR_TABS_ROW, r"^rally$", "war_rally_tab", (60, 25, 60, 15))


_AUTO_JOIN_LABEL = r"^auto-?join(ing)?[.…]*$"  # "Auto-Join" (off) / "Auto-joining..." (on)


def find_auto_join_button(frame: Frame) -> Target | None:
    """The big teal button at the bottom of the War screen (not the dialog). Its label is
    "Auto-Join" when the feature is off and "Auto-joining..." while it is running."""
    tokens = ocr(frame.image)
    if _has(tokens, r"timeremaining"):  # dialog is open on top
        return None
    seed = _first(tokens, _AUTO_JOIN_LABEL, R.WAR_AUTO_JOIN_BUTTON)
    if seed is None:
        return None
    body = button_body(frame.image, seed.box)
    return _target(frame, "nav", "auto_join_button", body, tokens, seed.score)


@dataclass(frozen=True)
class WarAutoJoin:
    state: str  # "off" (label "Auto-Join") | "running" (label "Auto-joining...") | "unknown"
    remaining: timedelta | None  # the HH:MM:SS above the button while running
    button: Target | None  # nav "auto_join_button"; opens the dialog, never Stop


def parse_war_auto_join(frame: Frame) -> WarAutoJoin:
    """Read the Auto-Join button state (and the countdown above it) from the War screen."""
    tokens = ocr(frame.image)
    button = find_auto_join_button(frame)
    seed = _first(tokens, _AUTO_JOIN_LABEL, R.WAR_AUTO_JOIN_BUTTON)
    if button is None or seed is None:
        return WarAutoJoin("unknown", None, None)
    if seed.compact.rstrip(".…").endswith("ing"):
        remaining = None
        for t in find_text(tokens, r"\d", R.WAR_AUTO_JOIN_TIME):
            remaining = parse_duration(t.text)
            if remaining is not None:
                break
        return WarAutoJoin("running", remaining, button)
    return WarAutoJoin("off", None, button)


def find_back_arrow(frame: Frame) -> Target | None:
    return _template_target(frame, ocr(frame.image), "back_arrow", R.BACK_ARROW_SEARCH,
                            "back_arrow")


def find_dialog_close_x(frame: Frame) -> Target | None:
    return _template_target(frame, ocr(frame.image), "close_x", R.DIALOG_CLOSE_SEARCH,
                            "dialog_close_x")


# ----------------------------------------------------------------- identify

_DISCONNECT = r"anotherdevice|loggedin|disconnect|reconnect|network"
_NAV_LABELS = r"^(conquest|heroes|backpack|shop|alliance|world)$"
_PANEL_MARKERS = (r"^wilderness$", r"buildingqueue$", r"troopstraining$", r"^town$")
_ALLIANCE_TILES = r"^(chests|territory|battle|tech|power|help|members|triumph|settings)$"


def _teal_pieces(image: np.ndarray, band: Box) -> list[tuple[Box, int]]:
    """(bbox, pixels) of the teal blobs inside `band` (full-frame coords)."""
    x, y, w, h = band
    hsv = cv2.cvtColor(image[y:y + h, x:x + w], cv2.COLOR_BGR2HSV)
    m = ((hsv[..., 0] >= 80) & (hsv[..., 0] <= 100) & (hsv[..., 1] > 90)
         & (hsv[..., 2] > 100)).astype(np.uint8)
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8))
    n, _, stats, _ = cv2.connectedComponentsWithStats(m, connectivity=4)
    return [((int(s[0]) + x, int(s[1]) + y, int(s[2]), int(s[3])), int(s[4]))
            for s in stats[1:] if s[4] > 120]


def _building_info_header(image: np.ndarray, tokens: list[OcrToken]
                          ) -> tuple[Box, list[OcrToken]] | None:
    """(button box, title tokens) of the sheet header: a "<Building> Lv. N" title on the left
    and, on the same row at the right end, the teal Upgrade button BODY. The label is not
    needed (the tutorial hand can hide it). Only the header row is searched, so the grey
    Upgrade button of a furniture item further down the sheet can never match. No home
    bottom-nav may be visible (the sheet covers it)."""
    if len({t.compact for t in find_text(tokens, _NAV_LABELS, R.BOTTOM_NAV)}) >= 3:
        return None
    for lv in find_text(tokens, r"lv\.?\d*$", R.BUILDING_INFO_TITLE):
        cy = lv.center[1]
        band = (R.BUILDING_INFO_BUTTON_X0, cy - 30, 720 - R.BUILDING_INFO_BUTTON_X0, 60)
        # The hand can cut the button into several blobs: take the union of those in the band.
        pieces = [p for p, _ in _teal_pieces(image, band)]
        if not pieces:
            continue
        x0 = min(p[0] for p in pieces)
        y0 = min(p[1] for p in pieces)
        x1 = max(p[0] + p[2] for p in pieces)
        y1 = max(p[1] + p[3] for p in pieces)
        box = (x0, y0, x1 - x0, y1 - y0)
        if not (90 <= box[2] <= 230 and 30 <= box[3] <= 62) or x1 < 640 or x0 <= lv.box[0] + lv.box[2]:
            continue
        title = [t for t in tokens if t.box[0] + t.box[2] <= x0 + 4 and abs(t.center[1] - cy) <= 30]
        return box, sorted(title, key=lambda t: t.box[0])
    return None


_COORDS = r"x:\d+\W?y:\d+"  # "#2646 X:981 Y:1022" / "X:1003, Y:1003" on the world map
_COST_TOKEN = r"^\d[\d.,]*[kmb]?/\d[\d.,]*[kmb]?$"


def _world_map_anchor(tokens: list[OcrToken]) -> OcrToken | None:
    """The bottom-right "Town" nav label (the city shows "World" there) PLUS a map-only UI
    anchor ("Marching" panel or a coordinate readout). The growth panel's own "Town" tab is
    in PANEL_TABS_ROW, never in the bottom nav."""
    town = _first(tokens, r"^town$", R.WORLD_NAV_TOWN)
    if town is None:
        return None
    if _has(tokens, r"^marching$") or _has(tokens, _COORDS):
        return town
    return None


def _building_menu_anchor(tokens: list[OcrToken]):
    """(Train label, [Details/Upgrade labels near it], details_seen) for the floating hex menu."""
    for train in find_text(tokens, r"^train$", R.BUILDING_MENU_AREA):
        near = [t for t in find_text(tokens, r"^details$|upgrade$", R.BUILDING_MENU_AREA)
                if abs(t.center[1] - train.center[1]) <= 90
                and abs(t.center[0] - train.center[0]) <= 450]
        if near:
            return train, near, any(t.compact == "details" for t in near)
    return None


def _upgrade_menu_labels(tokens: list[OcrToken]):
    """(Details, Upgrade) labels of the floating hex menu when they sit on one row, Details
    left of Upgrade, a hex apart (a third label - Train / Heal / ... - sits right of them).
    Works for any building; the building-info sheet has no Details label."""
    for det in find_text(tokens, r"^details$", R.BUILDING_MENU_AREA):
        for up in find_text(tokens, r"^upgrade$", R.BUILDING_MENU_AREA):
            if (abs(det.center[1] - up.center[1]) <= 45
                    and 80 <= up.center[0] - det.center[0] <= 300):
                return det, up
    return None


def _training_costs(tokens: list[OcrToken], region: Box = R.TRAIN_COSTS) -> list[OcrToken]:
    return find_text(tokens, _COST_TOKEN, region)


def _training_progress(tokens: list[OcrToken]) -> tuple[OcrToken | None, timedelta | None]:
    """The "Training  01:27:33" bar token and its countdown (None if not both visible)."""
    for bar in find_text(tokens, r"^(training|promoting)$", R.TRAIN_PROGRESS_BAR):
        for t in sorted(tokens, key=lambda t: t.box[0]):
            if t is not bar and abs(t.center[1] - bar.center[1]) <= 15 and t.box[0] > bar.box[0]:
                d = parse_duration(t.text)
                if d is not None:
                    return bar, d
    return None, None


def _training_state(tokens: list[OcrToken]) -> Screen | None:
    tabs = sum(1 for p in (r"^barracks$", r"^stable$", r"^ran[a-z]{2}$")
               if _has(tokens, p, R.TRAIN_TABS_ROW))
    title = _has(tokens, r"(infantry|cavalry|archers?)$", R.TRAIN_HEADER)
    speedups = _has(tokens, r"^speedups?$", R.TRAIN_BUTTON_ROW)
    bar, _ = _training_progress(tokens)
    if not (tabs >= 2 or (title and (_training_costs(tokens) or speedups
                                      or _has(tokens, r"^finish", R.TRAIN_BUTTON_ROW)))):
        return None
    return Screen.TRAINING_IN_PROGRESS if (speedups or bar is not None) else Screen.TRAINING


def identify(frame: Frame) -> Screen:
    """Classify the frame from stable anchors only (never whole-screen similarity)."""
    tokens = ocr(frame.image)

    if _has(tokens, _DISCONNECT, R.DIALOG_CENTRAL):
        return Screen.DISCONNECTED

    if _has(tokens, r"^getmore$") and (_has(tokens, r"replenishall") or _has(tokens, r"^use$")):
        return Screen.GET_MORE

    if _tech_popup_anchor(tokens) is not None:
        return Screen.TECH_NODE_POPUP
    if _tech_tree_anchor(frame.image, tokens):
        return Screen.TECH_TREE

    if _has(tokens, r"^requirements$") and (
        _has(tokens, r"^upgrade") and not all(
            re.search("bonus", t.compact) for t in find_text(tokens, r"^upgrade"))
        or _has(tokens, r"^finish")
    ):
        return Screen.UPGRADE

    if _has(tokens, r"^auto-?join$", R.AUTO_JOIN_TITLE) and _has(tokens, r"timeremaining"):
        return Screen.AUTO_JOIN

    war_tabs = {t.compact for t in find_text(tokens, r"^(rally|solo|events)$", R.WAR_TABS_ROW)}
    if war_tabs and (_has(tokens, r"^war$", R.HEADER_BAND) or len(war_tabs) == 3):
        return Screen.WAR  # all three tabs also suffice when the title is covered

    if _has(tokens, r"^alliance$", R.HEADER_BAND) and len(
            find_text(tokens, _ALLIANCE_TILES)) >= 2:
        return Screen.ALLIANCE

    if _has(tokens, r"^soldierpromotion$", R.PROMO_TITLE):
        return Screen.PROMOTION  # before the training check: the blurred screen behind still reads

    training = _training_state(tokens)
    if training is not None:
        return training

    menu = _building_menu_anchor(tokens)
    if menu is not None and (menu[2] or _building_info_header(frame.image, tokens) is None):
        return Screen.BUILDING_MENU
    if _upgrade_menu_labels(tokens) is not None and _building_info_header(frame.image, tokens) is None:
        return Screen.BUILDING_MENU  # Details / Upgrade / Heal (or any third hex) menu

    if _building_info_header(frame.image, tokens) is not None:
        return Screen.BUILDING_INFO

    panel_hits = sum(
        1 for p in _PANEL_MARKERS
        if _has(tokens, p, R.PANEL_AREA)
    )
    if panel_hits >= 2:
        return Screen.HOME_PANEL_OPEN

    if _world_map_anchor(tokens) is not None:
        return Screen.WORLD_MAP

    nav_hits = len({t.compact for t in find_text(tokens, _NAV_LABELS, R.BOTTOM_NAV)})
    if nav_hits >= 3 or (nav_hits >= 2 and find_panel_open_tab(frame) is not None):
        return Screen.HOME
    return Screen.UNKNOWN


# --------------------------------------------------------- Building Queue


@dataclass(frozen=True)
class QueueRow:
    index: int
    state: str  # "busy" | "idle" | "completed" | "unknown"
    label: str
    remaining: timedelta | None  # busy: build time left (the timer on the progress bar)
    idle_window: timedelta | None  # idle: the "Idle(HH:MM:SS Remaining)" VIP time left
    arrow: Target | None  # kind "nav", name "queue_arrow"
    box: Box = (0, 0, 0, 0)  # union of the row's text tokens
    texts: tuple[str, ...] = ()


BUILDING_QUEUE = (r"buildingqueue$", (r"troopstraining$", r"techresearch$"))

_IDLE = re.compile(r"^[il]dle", re.IGNORECASE)
_COMPLETED = re.compile(r"^c[o0]mplete[dt]?$", re.IGNORECASE)
_BUSY_WORD = re.compile(r"(upgrad|train|research|build|promot)ing", re.IGNORECASE)


def _union(boxes: list[Box]) -> Box:
    x0 = min(b[0] for b in boxes)
    y0 = min(b[1] for b in boxes)
    x1 = max(b[0] + b[2] for b in boxes)
    y1 = max(b[1] + b[3] for b in boxes)
    return x0, y0, x1 - x0, y1 - y0


def _cluster_lines(tokens: list[OcrToken], gap: int = 10) -> list[list[OcrToken]]:
    clusters: list[list[OcrToken]] = []
    bottom = -10**6
    for t in sorted(tokens, key=lambda t: t.box[1]):
        if not clusters or t.box[1] > bottom + gap:
            clusters.append([t])
            bottom = t.box[1] + t.box[3]
        else:
            clusters[-1].append(t)
            bottom = max(bottom, t.box[1] + t.box[3])
    return clusters


def _classify_row(tokens: list[OcrToken]) -> tuple[str, str, timedelta | None, timedelta | None]:
    tokens = sorted(tokens, key=lambda t: (t.box[1], t.box[0]))
    idle_tok = next((t for t in tokens if _IDLE.match(t.compact)), None)
    done_tok = next((t for t in tokens if _COMPLETED.match(t.compact)), None)
    timer = None
    for t in tokens:
        if t is idle_tok or t is done_tok:
            continue
        if len(t.compact) <= 12 and parse_duration(t.text) is not None:
            timer = t
            break
    label_tok = next((t for t in tokens if t is not idle_tok and t is not timer
                      and t is not done_tok), None)
    label = label_tok.text if label_tok else ""
    if idle_tok is not None:
        return "idle", label, None, parse_duration(idle_tok.text)
    if done_tok is not None:  # troop rows: green tick on the arrow, text "Completed"
        return "completed", label, None, None
    if timer is not None:
        return "busy", label, parse_duration(timer.text), None
    if any(_BUSY_WORD.search(t.text) for t in tokens):
        return "busy", label, None, None
    return "unknown", label, None, None


def parse_section(frame: Frame, header: tuple[str, tuple[str, ...]] = BUILDING_QUEUE
                  ) -> list[QueueRow]:
    """Rows of one growth-panel section (default: Building Queue).

    `header` = (own header regex, next-header regexes). Headers are the left-aligned
    tokens; row labels are centred, which keeps "Building Queue 2" apart from the header.
    The row count is dynamic: rows are text clusters between this header and the next one,
    plus any teal arrow with no text beside it (reported as "unknown").
    """
    own, nexts = header
    tokens = ocr(frame.image, R.PANEL_AREA)
    left = lambda pattern: [t for t in find_text(tokens, pattern) if t.box[0] < R.PANEL_HEADER_MAX_X]
    heads = left(own)
    if not heads:
        return []
    top = heads[0].box[1] + heads[0].box[3]
    bottom = R.PANEL_AREA[1] + R.PANEL_AREA[3]
    for p in nexts:
        for t in left(p):
            if t.box[1] > top:
                bottom = min(bottom, t.box[1])

    x0, x1 = R.PANEL_ROW_TEXT_X
    row_tokens = [t for t in tokens if x0 <= t.center[0] <= x1 and top <= t.center[1] < bottom
                  and t not in heads]
    clusters = _cluster_lines(row_tokens)

    ax, ay, aw, ah = R.PANEL_ARROW_COLUMN
    arrows = [(s, b) for s, b in match_template_all(
        frame.image, "queue_arrow", (ax, max(ay, top - 10), aw, bottom - max(ay, top - 10)),
        TEMPLATE_THRESHOLD, min_distance=30)]

    rows: list[dict] = [{"tokens": c, "arrow": None} for c in clusters]
    for score, box in arrows:
        cy = box[1] + box[3] // 2
        best, best_d = None, 40
        for row in rows:
            span = _union([t.box for t in row["tokens"]])
            d = abs(span[1] + span[3] // 2 - cy)
            if d < best_d and (row["arrow"] is None):
                best, best_d = row, d
        if best is not None:
            best["arrow"] = (score, box)
        else:
            rows.append({"tokens": [], "arrow": (score, box)})

    def row_y(row) -> int:
        if row["tokens"]:
            b = _union([t.box for t in row["tokens"]])
            return b[1] + b[3] // 2
        return row["arrow"][1][1] + row["arrow"][1][3] // 2

    rows.sort(key=row_y)
    all_tokens = ocr(frame.image)
    out = []
    for i, row in enumerate(rows):
        toks = row["tokens"]
        state, label, remaining, idle_window = _classify_row(toks) if toks else (
            "unknown", "", None, None)
        arrow = None
        if row["arrow"] is not None:
            score, box = row["arrow"]
            arrow = _target(frame, "nav", "queue_arrow", box, all_tokens, score)
        out.append(QueueRow(
            i, state, label, remaining, idle_window, arrow,
            _union([t.box for t in toks]) if toks else (0, 0, 0, 0),
            tuple(t.text for t in toks),
        ))
    return out


def parse_building_queue(frame: Frame) -> list[QueueRow]:
    return parse_section(frame, BUILDING_QUEUE)


# ----------------------------------------------------------- Upgrade screen


@dataclass(frozen=True)
class Requirement:
    name: str  # label text; "" for resource rows (their icon carries the meaning)
    have: int | None
    need: int | None
    ok: bool


@dataclass(frozen=True)
class UpgradeInfo:
    title: str
    requirements: list[Requirement]
    upgrade_button: Target | None  # kind "button", name "Upgrade"; never Finish
    upgrade_duration: timedelta | None
    finish_seen: bool
    close_x: Target | None


_FRACTION = re.compile(r"([\d][\d.,]*\s*[KkMmBb]?)\s*/\s*([\d][\d.,]*\s*[KkMmBb]?)")


def _green_tick(image: np.ndarray, cy: int) -> bool:
    x, w = R.UPGRADE_TICK_X
    y0 = max(0, cy - 24)
    hsv = cv2.cvtColor(image[y0:cy + 24, x:x + w], cv2.COLOR_BGR2HSV)
    green = (hsv[..., 0] >= 45) & (hsv[..., 0] <= 80) & (hsv[..., 1] > 110) & (hsv[..., 2] > 110)
    return int(green.sum()) >= 30


def parse_upgrade_screen(frame: Frame) -> UpgradeInfo | None:
    """Parse the building Upgrade dialog (layout from PLAN.md Revision 1; no native
    fixture yet, so this is written defensively around OCR token positions)."""
    tokens = ocr(frame.image)
    req = _first(tokens, r"^requirements$")
    if req is None:
        return None
    bonus = _first(tokens, r"^upgradebonus$")
    title = ""
    anchor_y = bonus.center[1] if bonus else req.center[1]
    cands = [t for t in tokens if 150 <= t.center[0] <= 570 and anchor_y - 110 < t.center[1]
             < anchor_y - 15 and not (t.box[0] > 560 and t.box[1] < 70)]
    if cands:
        title = max(cands, key=lambda t: t.center[1]).text
    else:  # the big outlined title is often skipped by the full-frame pass
        found = ocr_crop(frame.image, (150, max(0, anchor_y - 100), 420, 75))
        if found:
            title = max(found, key=lambda t: t.box[2] * t.box[3]).text

    button_seeds = [t for t in tokens if t.center[1] > req.center[1]
                    and re.match(r"^(upgrade|finish)", t.compact)
                    and not t.compact.startswith("upgradebonus")]
    stop_y = min([t.box[1] for t in button_seeds]
                 + [t.box[1] for t in find_text(tokens, r"^original")] + [R.UPGRADE_BUTTON_ROW[1]])
    rows = _cluster_rows([t for t in tokens if req.center[1] + 10 < t.center[1] < stop_y
                          and 60 <= t.center[0] <= 660], gap=14)
    requirements = []
    for row in rows:
        text = " ".join(t.text for t in sorted(row, key=lambda t: t.box[0]))
        cy = int(np.mean([t.center[1] for t in row]))
        m = _FRACTION.search(text)
        have = need = None
        name = text
        if m:
            have, need = parse_amount(m.group(1).strip()), parse_amount(m.group(2).strip())
            name = (text[:m.start()] + text[m.end():]).strip()
        tick = _green_tick(frame.image, cy)
        ok = tick or (have is not None and need is not None and have >= need)
        requirements.append(Requirement(name, have, need, ok))

    upgrade_button = None
    duration = None
    for seed in button_seeds:
        if not seed.compact.startswith("upgrade"):
            continue
        target = _button_target(frame, tokens, seed, "Upgrade")
        if target is not None:
            upgrade_button = target
            for text in target.texts:
                duration = parse_duration(text)
                if duration is not None:
                    break
            break
    if upgrade_button is None and requirements and all(r.ok for r in requirements):
        # The tutorial hand can hide the label: the teal body beside Finish, with the clock or
        # time (or an "Up..." fragment) as evidence, is the Upgrade button. Never when a
        # requirement is unmet.
        upgrade_button = _teal_by_colour(frame, tokens, "Upgrade", _UPGRADE_FRAGMENT,
                                         R.UPGRADE_FALLBACK_ROW)
        if upgrade_button is not None:
            for text in upgrade_button.texts:
                duration = parse_duration(text)
                if duration is not None:
                    break
    return UpgradeInfo(
        title=title,
        requirements=requirements,
        upgrade_button=upgrade_button,
        upgrade_duration=duration,
        finish_seen=_has(tokens, r"^finish"),
        close_x=find_dialog_close_x(frame),
    )


def _cluster_rows(tokens: list[OcrToken], gap: int = 14) -> list[list[OcrToken]]:
    rows: list[list[OcrToken]] = []
    for t in sorted(tokens, key=lambda t: t.center[1]):
        if rows and abs(t.center[1] - np.mean([u.center[1] for u in rows[-1]])) <= gap:
            rows[-1].append(t)
        else:
            rows.append([t])
    return rows


# ---------------------------------------------------------- Building info sheet


@dataclass(frozen=True)
class BuildingInfo:
    title: str  # e.g. "Defense Tower Lv.9" (OCR text, informational only)
    upgrade_button: Target | None  # kind "button", name "Upgrade"; never Equipped/Finish


def parse_building_info(frame: Frame) -> BuildingInfo | None:
    """The sheet shown at the bottom after the queue arrow scrolls to a building. Only the
    teal Upgrade button BODY in the sheet header row (beside the "<Building> Lv. N" title) is
    returned, found by colour so a hand over its label does not matter; other buttons (the
    grey Equipped / furniture Upgrade, ...) are ignored."""
    tokens = ocr(frame.image)
    header = _building_info_header(frame.image, tokens)
    if header is None:
        return None
    box, title_tokens = header
    title = " ".join(t.text for t in title_tokens)
    if any(_FORBIDDEN_IN_BODY.search(t.text) for t in tokens_in_box(tokens, box)):
        return BuildingInfo(title, None)
    return BuildingInfo(title, _target(frame, "button", "Upgrade", box, tokens, 0.9))


# ------------------------------------------------------------ Get More dialog


@dataclass(frozen=True)
class GetMoreItem:
    name: str
    count: int | None
    secured: bool
    use_button: Target | None  # kind "button", name "Use"


@dataclass(frozen=True)
class GetMoreInfo:
    resource: str
    have: int | None
    need: int | None
    items: list[GetMoreItem]
    replenish_all: Target | None  # kind "button", name "Replenish All"
    close_x: Target | None


def parse_get_more(frame: Frame) -> GetMoreInfo | None:
    """Parse the "Get More" resource-shortfall dialog (no native fixture yet; layout from
    the user's cropped capture)."""
    tokens = ocr(frame.image)
    head = _first(tokens, r"^getmore$")
    if head is None:
        return None

    resource, have, need = "", None, None
    bar = next((t for t in tokens if t.center[1] > head.center[1]
                and re.fullmatch(r"[\d,]+/[\d,]+", t.compact)), None)
    if bar is not None:
        a, b = bar.compact.split("/")
        have, need = parse_amount(a), parse_amount(b)
        above = [t for t in tokens if t.center[1] < bar.center[1] - 5
                 and t.center[1] > head.center[1] + 15 and re.fullmatch(r"[A-Za-z ]+", t.text)]
        if above:
            resource = max(above, key=lambda t: t.center[1]).text

    items = []
    uses = [t for t in tokens if t.compact == "use"]
    for use in uses:
        cy = use.center[1]
        names = [t for t in tokens if t.box[0] + t.box[2] < use.box[0] and cy - 55 <= t.center[1]
                 <= cy - 12 and t.center[0] > 130]
        name_tok = max(names, key=lambda t: t.center[1]) if names else None
        desc = [t for t in tokens if t.box[0] + t.box[2] < use.box[0] and cy - 12 < t.center[1]
                <= cy + 22 and t.center[0] > 130]
        counts = [t for t in tokens if re.fullmatch(r"\d{1,4}", t.compact)
                  and cy + 8 <= t.center[1] <= cy + 62
                  and name_tok is not None and t.center[0] < name_tok.box[0]]
        text = " ".join(t.text for t in ([name_tok] if name_tok else []) + desc)
        items.append(GetMoreItem(
            name=name_tok.text if name_tok else "",
            count=int(counts[0].compact) if counts else None,
            secured="secured" in text.lower().replace(" ", ""),
            use_button=_button_target(frame, tokens, use, "Use"),
        ))

    replenish = _first(tokens, r"replenish(all|aii|ali)")
    return GetMoreInfo(
        resource=resource, have=have, need=need, items=items,
        replenish_all=_button_target(frame, tokens, replenish, "Replenish All") if replenish
        else None,
        close_x=find_dialog_close_x(frame),
    )


# ------------------------------------------------------------ Auto-Join dialog


@dataclass(frozen=True)
class AutoJoinInfo:
    state: str  # "locked" | "running" | "unknown"
    remaining: timedelta | None
    position: str  # text after "Current Position:", e.g. "No. 19" or "Locked"; "" if unread
    rearm_button: Target | None  # Enable or Restart; NEVER Stop
    close_x: Target | None


def parse_auto_join(frame: Frame) -> AutoJoinInfo:
    tokens = ocr(frame.image)
    state, remaining, position = "unknown", None, ""
    status = _first(tokens, r"timeremaining", R.AUTO_JOIN_STATUS)
    if status is not None:
        line = line_text(tokens, status)
        remaining = parse_duration(line.split(":", 1)[1] if ":" in line else line)
        if remaining is not None:
            state = "running"
        elif re.search(r"locked", line, re.IGNORECASE):
            state = "locked"
    pos = _first(tokens, r"currentposition", R.AUTO_JOIN_STATUS)
    if pos is not None:
        line = line_text(tokens, pos)
        position = line.split(":", 1)[1].strip() if ":" in line else ""

    rearm = None
    seed = _first(tokens, r"^(enable|restart)$", R.AUTO_JOIN_BUTTONS)
    if seed is not None:
        rearm = _button_target(frame, tokens, seed,
                               "Enable" if seed.compact == "enable" else "Restart")
    return AutoJoinInfo(state, remaining, position, rearm, find_dialog_close_x(frame))


# ------------------------------------------------------------- World map


def find_world_town_button(frame: Frame) -> Target | None:
    """The bottom-right "Town" nav button that returns from the world map to the city.
    None unless the frame really is the world map (so it is never offered in the city)."""
    tokens = ocr(frame.image)
    town = _world_map_anchor(tokens)
    if town is None:
        return None
    x, y, w, h = town.box
    # Grows up only a little (the castle icon sits above the label); stays on screen.
    x0, y0 = max(0, x - 10), max(0, y - 12)
    box = (x0, y0, min(w + 20, 720 - x0), min(h + 18, 1280 - y0))
    return _target(frame, "nav", "world_town_button", box, tokens, town.score)


# ------------------------------------------------- Troop training (growth panel)


@dataclass(frozen=True)
class TroopRow:
    index: int
    troop: str  # "infantry" | "cavalry" | "archer" | "unknown"
    state: str  # "idle" | "completed" | "busy" | "unknown"
    label: str
    remaining: timedelta | None
    arrow: Target | None  # kind "nav", name "queue_arrow"
    check: Target | None = None  # Completed rows only: the green tick hex, nav "queue_check"


TROOPS_TRAINING = (r"troopstraining$", (r"techresearch$",))


def _troop_of(text: str) -> str:
    c = re.sub(r"\s+", "", text).lower()
    for key, name in (("infan", "infantry"), ("cava", "cavalry"), ("arche", "archer")):
        if key in c:
            return name
    return "unknown"


def _find_check_hex(frame: Frame, tokens: list[OcrToken], row: QueueRow) -> Target | None:
    """The green-teal hexagon with a white tick that a Completed row shows instead of the
    teal arrow hex (hue ~79 vs ~92). Searched only in the arrow column and the row's own
    band, so it can never come from another row."""
    ax, ay, aw, ah = R.PANEL_ARROW_COLUMN
    cy = row.box[1] + row.box[3] // 2
    y0, y1 = max(ay, cy - 45), min(ay + ah, cy + 45)
    if y1 <= y0:
        return None
    hsv = cv2.cvtColor(frame.image[y0:y1, ax:ax + aw], cv2.COLOR_BGR2HSV)
    m = ((hsv[..., 0] >= 66) & (hsv[..., 0] <= 84) & (hsv[..., 1] > 150)
         & (hsv[..., 2] > 170)).astype(np.uint8)
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8))
    n, _, stats, _ = cv2.connectedComponentsWithStats(m, connectivity=4)
    best = None
    for s in stats[1:]:
        if s[4] >= 800 and 36 <= s[2] <= 64 and 36 <= s[3] <= 64 and (best is None or s[4] > best[4]):
            best = s
    if best is None:
        return None
    box = (int(best[0]) + ax, int(best[1]) + y0, int(best[2]), int(best[3]))
    return _target(frame, "nav", "queue_check", box, tokens, 0.9)


def parse_troop_rows(frame: Frame) -> list[TroopRow]:
    """Infantry / Cavalry / Archer rows of the growth panel's Troops Training group. A
    Completed row carries `check` (the tick hex) instead of `arrow`."""
    tokens = ocr(frame.image)
    out = []
    for r in parse_section(frame, TROOPS_TRAINING):
        check = _find_check_hex(frame, tokens, r) if r.state == "completed" else None
        out.append(TroopRow(r.index, _troop_of(r.label), r.state, r.label, r.remaining, r.arrow,
                            check))
    return out


# ---------------------------------------------------- Building menu (hex menu)

MENU_HEX = 72  # side of the Train hex body box
MENU_HEX_ABOVE_LABEL = 48  # a hex centre sits this far above the top of its label


def _hex_zone(label: OcrToken, size: int) -> Box:
    cx, top = label.center[0], label.box[1]
    return (cx - size // 2, top - MENU_HEX_ABOVE_LABEL - size // 2, size, size)


@dataclass(frozen=True)
class BuildingMenu:
    title: str  # e.g. "Barracks" if read, else ""
    train_button: Target | None  # kind "button", name "Train"; never Upgrade / Details


def parse_building_menu(frame: Frame) -> BuildingMenu | None:
    """The floating Details / Upgrade / Train menu. The Train box is the hex body above the
    detected "Train" label (labels sit under their hex); it is refused if it would touch the
    Upgrade/Details labels or their hexes. Geometry is only validated on a derived,
    approximate image (tests/fixtures/derived); there is no native capture yet."""
    tokens = ocr(frame.image)
    anchor = _building_menu_anchor(tokens)
    if anchor is None:
        return None
    train, others, _ = anchor
    title_tok = next((t for t in find_text(tokens, r"^(barracks|stable|archeryrange|range)$",
                                            R.BUILDING_MENU_AREA)
                      if t.center[1] < train.center[1]), None)
    title = title_tok.text if title_tok else ""
    box = _hex_zone(train, MENU_HEX)
    x, y, w, h = box
    if x < 0 or y < 0 or x + w > 720 or y + h > 1280 or boxes_overlap(box, train.box):
        return BuildingMenu(title, None)
    for o in others:
        if boxes_overlap(box, o.box) or boxes_overlap(box, _hex_zone(o, 90)):
            return BuildingMenu(title, None)
    return BuildingMenu(title, Target("button", "Train", tuple(int(v) for v in box), frame.id,
                                      (train.text,), float(train.score)))


def parse_upgrade_hex(frame: Frame) -> Target | None:
    """The 'Upgrade' hex of the floating Details / Upgrade / <third> menu, for the construction
    task only (nav "menu_upgrade_hex"). The box is the hex body above the OCR label "Upgrade"
    (the hand may hide the hex itself, never its label); it is refused if it would touch the
    Details label/hex or any other label (Heal, Train, ...), or leave the screen."""
    tokens = ocr(frame.image)
    pair = _upgrade_menu_labels(tokens)
    if pair is None:
        return None
    det, up = pair
    box = _hex_zone(up, MENU_HEX)
    x, y, w, h = box
    if x < 0 or y < 0 or x + w > 720 or y + h > 1280 or boxes_overlap(box, up.box):
        return None
    for o in find_text(tokens, r"^[a-z]{3,12}$", R.BUILDING_MENU_AREA):
        if o is up or o.center[1] < up.center[1] - 40 or o.center[1] > up.center[1] + 40:
            continue
        if boxes_overlap(box, o.box) or boxes_overlap(box, _hex_zone(o, 90)):
            return None
    if det.center[0] >= up.center[0]:
        return None
    return Target("nav", "menu_upgrade_hex", tuple(int(v) for v in box), frame.id, (up.text,),
                  float(up.score))


# ------------------------------------------------------------ Building at the camera centre

def parse_building_at_camera(frame: Frame, after_tap: bool = False) -> Target | None:
    """The building body at the screen centre (nav "building_at_camera"), for ONE tap that
    collects finished troops (a bubble floats above it) after a queue-arrow or tick tap moved
    the camera there and no menu/sheet opened. Offered only when the caller says it just made
    such a tap (`after_tap`), the screen is plain HOME (bottom nav, no popup, menu, sheet,
    panel, world map or disconnect) and no OCR text (button, price, label) touches the box."""
    if not after_tap or identify(frame) is not Screen.HOME:
        return None
    box = R.CAMERA_BUILDING_BOX
    if any(boxes_overlap(box, t.box) for t in ocr(frame.image)):
        return None
    return Target("nav", "building_at_camera", box, frame.id, (), 0.8)


# ------------------------------------------------------------ Tutorial hand dismissal

HAND_POPUP_AREA: Box = (0, 330, 720, 950)  # popup sheets only; the HUD's gold icons stay out of it
_DISMISS_BOX = (80, 24)  # the target box: one tap lands inside it, the blank window is bigger
_DISMISS_PAD = (28, 14)  # extra blank margin around the box that is verified as well
_TAN_HSV = ((8, 26), (25, 130), (165, 250))  # the sheet header strip colour: (H, S, V) ranges


def _blank_window_ok(frame: Frame, tokens: list[OcrToken], box: Box) -> bool:
    """True when the box plus its margin is a flat tan patch of a sheet header: tan colour
    throughout, no OCR text near it, nothing teal / orange / dark / white-ish, almost no edges."""
    px, py = _DISMISS_PAD
    x, y, w, h = box
    x0, y0, x1, y1 = x - px, y - py, x + w + px, y + h + py
    if x0 < 0 or y0 < 0 or x1 > 720 or y1 > 1280:
        return False
    win = (x0, y0, x1 - x0, y1 - y0)
    if any(boxes_overlap(win, t.box) for t in tokens):
        return False
    crop = frame.image[y0:y1, x0:x1]
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    (h0, h1), (s0, s1), (v0, v1) = _TAN_HSV
    tan = ((hsv[..., 0] >= h0) & (hsv[..., 0] <= h1) & (hsv[..., 1] >= s0)
           & (hsv[..., 1] <= s1) & (hsv[..., 2] >= v0) & (hsv[..., 2] <= v1))
    if tan.mean() < 0.97:  # also rules out teal, orange, dark outlines and the white glove
        return False
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    return float((cv2.Canny(gray, 40, 120) > 0).mean()) < 0.01


def _info_dismiss_spot(frame: Frame, tokens: list[OcrToken]) -> Box | None:
    """Building info sheet: the header strip between the "<Building> Lv. N (!)" title and the
    teal Upgrade button."""
    header = _building_info_header(frame.image, tokens)
    if header is None:
        return None
    button, title = header
    if not title:
        return None
    title_right = max(t.box[0] + t.box[2] for t in title) + 45  # the "(!)" icon follows the title
    if button[0] - title_right < 150:
        return None
    cx = (title_right + button[0]) // 2
    cy = int(np.mean([t.center[1] for t in title]))
    return (cx - _DISMISS_BOX[0] // 2, cy - _DISMISS_BOX[1] // 2) + _DISMISS_BOX


def _upgrade_dismiss_spot(frame: Frame, tokens: list[OcrToken]) -> Box | None:
    """Requirements screen: the header strip right of the building title (x >= 430)."""
    title = [t for t in tokens if 470 <= t.center[1] <= 560 and t.box[0] < 400]
    if not title:
        return None
    title_right = max(t.box[0] + t.box[2] for t in title) + 110  # "Lv. N" may not be read
    cx = max(430, title_right + 60)
    if cx > 600:
        return None
    cy = int(np.mean([t.center[1] for t in title]))
    return (cx - _DISMISS_BOX[0] // 2, cy - _DISMISS_BOX[1] // 2) + _DISMISS_BOX


def parse_dismiss_hand(frame: Frame) -> Target | None:
    """A blank spot inside a known popup that makes the tutorial hand go away (nav
    "dismiss_hand"), for the construction task only. Offered only when the screen is the
    building info sheet or the requirements screen, the hand is really in view, and the spot
    verifies as flat blank header strip. The map behind a popup must never be tapped (that
    closes the window), so there is no fallback position. The training screen and the floating
    hex menu have no verified blank spot: they are not handled (their buttons are found by
    colour anyway)."""
    screen = identify(frame)
    if screen not in (Screen.BUILDING_INFO, Screen.UPGRADE):
        return None
    if find_tutorial_hand(frame.image, HAND_POPUP_AREA) is None:
        return None
    tokens = ocr(frame.image)
    box = (_info_dismiss_spot if screen == Screen.BUILDING_INFO else _upgrade_dismiss_spot)(
        frame, tokens)
    if box is None or not _blank_window_ok(frame, tokens, box):
        return None
    return Target("nav", "dismiss_hand", box, frame.id, (), 0.9)


# ------------------------------------------------------------ Disconnected ("Tips") dialog

def parse_reconnect_button(frame: Frame) -> Target | None:
    """The teal 'Reconnect' button of the "account logged in on another device" dialog (nav
    "reconnect_button"). Only ever produced on a DISCONNECTED screen: the dialog message must
    be present, the OCR label must read exactly 'Reconnect', and the box is the teal button body
    around that label. The sibling 'Contact Us' button is never returned: its label must not
    sit inside the box and the box must lie right of it."""
    tokens = ocr(frame.image)
    # the message itself, not just the button label (which also matches _DISCONNECT)
    if not _has(tokens, r"anotherdevice|loggedin|disconnect|network", R.DIALOG_CENTRAL):
        return None
    labels = find_text(tokens, r"^reconnect$", R.DISCONNECT_BUTTON_ROW)
    if len(labels) != 1:
        return None
    label = labels[0]
    contacts = find_text(tokens, r"^contact", R.DISCONNECT_BUTTON_ROW)
    for piece, _ in _teal_pieces(frame.image, R.DISCONNECT_BUTTON_ROW):
        x, y, w, h = piece
        cx, cy = label.center
        if not (x <= cx <= x + w and y <= cy <= y + h):
            continue
        if not (100 <= w <= 400 and 30 <= h <= 90):
            return None
        if any(boxes_overlap(piece, c.box) for c in contacts):
            return None
        if any(c.center[0] >= cx for c in contacts):  # Reconnect is the right-hand button
            return None
        return Target("nav", "reconnect_button", piece, frame.id, (label.text,), float(label.score))
    return None


# ------------------------------------------------------------ Training screen

_TRAIN_DENY = re.compile(r"finish|stop|speed[ -]?up|gem|\bbuy|purchase", re.IGNORECASE)
_GARBLED_TIME = re.compile(r"^\S{1,4}[:;]\S{1,4}[:;]\S{1,4}$")  # clock text the hand half-covers


@dataclass(frozen=True)
class TrainingInfo:
    title: str
    troop: str  # from the title; "unknown" if not read
    costs: list[Requirement]  # food / wood / stone / iron as have/need (name "")
    shortfall: bool  # any cost with have < need, or red cost numbers
    train_button: Target | None  # kind "button", name "Train"; never Finish / Speedups
    train_duration: timedelta | None
    quantity: int | None  # number box next to the slider; None if unread
    label_seen: bool  # "Train" was OCR-read on the button (False: fallback or no button)
    back_arrow: Target | None


@dataclass(frozen=True)
class TrainingProgress:
    title: str
    troop: str
    remaining: timedelta | None  # the Training bar countdown
    detail: str  # e.g. "Training 220 Veteran Infantry"
    back_arrow: Target | None  # the only tappable thing (no Speedups / Finish / cancel "-")


def _inside_box(point: tuple[int, int], box: Box) -> bool:
    x, y, w, h = box
    return x <= point[0] < x + w and y <= point[1] < y + h


def _training_title(frame: Frame, tokens: list[OcrToken]) -> str:
    cands = [t for t in tokens if _inside_box(t.center, R.TRAIN_HEADER) and t.box[0] > 100
             and re.search(r"[a-z]{4}", t.text, re.IGNORECASE)]
    if not cands:  # big outlined titles are sometimes skipped by the full-frame pass
        cands = [t for t in ocr_crop(frame.image, R.TRAIN_HEADER) if t.box[0] > 100]
    return max(cands, key=lambda t: t.box[2] * t.box[3]).text if cands else ""


def _red_text(image: np.ndarray, box: Box) -> bool:
    x, y, w, h = box
    hsv = cv2.cvtColor(image[max(0, y):y + h, max(0, x):x + w], cv2.COLOR_BGR2HSV)
    if hsv.size == 0:
        return False
    red = ((hsv[..., 0] <= 8) | (hsv[..., 0] >= 172)) & (hsv[..., 1] >= 140) & (hsv[..., 2] >= 170)
    return int(red.sum()) >= 15


def _parse_costs(frame: Frame, tokens: list[OcrToken], region: Box = R.TRAIN_COSTS
                 ) -> tuple[list[Requirement], bool]:
    costs, short = [], False
    for t in sorted(_training_costs(tokens, region), key=lambda t: (t.center[1] // 30, t.box[0])):
        a, b = t.text.replace(" ", "").split("/", 1)
        have, need = parse_amount(a), parse_amount(b)
        ok = have is not None and need is not None and have >= need
        short = short or (have is not None and need is not None and have < need) \
            or _red_text(frame.image, t.box)
        costs.append(Requirement("", have, need, ok))
    # OCR may split or garble a red cost ("1.2K/26,40O"): any digit token with red text in the
    # cost area also counts, whether or not it parsed as have/need.
    if not short:
        short = any(_red_text(frame.image, t.box) for t in find_text(tokens, r"\d", region))
    return costs, short


def _teal_fraction(image: np.ndarray, box: Box) -> float:
    x, y, w, h = box
    hsv = cv2.cvtColor(image[y:y + h, x:x + w], cv2.COLOR_BGR2HSV)
    if hsv.size == 0:
        return 0.0
    m = (hsv[..., 0] >= 80) & (hsv[..., 0] <= 100) & (hsv[..., 1] > 90) & (hsv[..., 2] > 100)
    return float(m.mean())


_LABEL_FRAGMENT = re.compile(r"^tr(a(i(n)?)?)?$", re.IGNORECASE)  # "Tr" / "Trai" under the hand
_UPGRADE_FRAGMENT = re.compile(r"^up(g(r(a(d(e)?)?)?)?)?$", re.IGNORECASE)  # "Upg" under the hand
_ORANGE = ((8, 25), 150, 150)  # Finish button: hue range, min saturation, min value


def _clock_icon(image: np.ndarray, body: Box) -> bool:
    """True if the small orange/brown clock ring of the Train button is visible in the left
    part of `body` (a compact ~24 px blob; the teal body itself has no such hue)."""
    x, y, w, h = body
    x1 = x + int(w * 0.45)
    hsv = cv2.cvtColor(image[y:y + h, x:x1], cv2.COLOR_BGR2HSV)
    m = ((hsv[..., 0] >= 5) & (hsv[..., 0] <= 24) & (hsv[..., 1] > 100)
         & (hsv[..., 2] > 100)).astype(np.uint8)
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    n, _, stats, _ = cv2.connectedComponentsWithStats(m, connectivity=8)
    return any(s[4] >= 80 and 14 <= s[2] <= 40 and 14 <= s[3] <= 40 for s in stats[1:])


def _row_component_boxes(image: np.ndarray, hue: tuple[int, int], min_sat: int, min_val: int,
                         row: Box = R.TRAIN_BUTTON_ROW) -> list[tuple[Box, int]]:
    """(bbox, pixel count) of every blob of the given colour inside the button row."""
    x, y, w, h = row
    hsv = cv2.cvtColor(image[y:y + h, x:x + w], cv2.COLOR_BGR2HSV)
    m = ((hsv[..., 0] >= hue[0]) & (hsv[..., 0] <= hue[1])
         & (hsv[..., 1] > min_sat) & (hsv[..., 2] > min_val)).astype(np.uint8)
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8))
    n, _, stats, _ = cv2.connectedComponentsWithStats(m, connectivity=4)
    return [((int(s[0]) + x, int(s[1]) + y, int(s[2]), int(s[3])), int(s[4]))
            for s in stats[1:] if s[4] > 300]


def _finish_anchor(frame: Frame, tokens: list[OcrToken], row: Box = R.TRAIN_BUTTON_ROW
                   ) -> tuple[int, int] | None:
    """(right edge x, centre y) of the Finish button: its OCR label, else its orange body."""
    finish = _first(tokens, r"^finish", row)
    if finish is not None:
        return finish.box[0] + finish.box[2], finish.center[1]
    for (bx, by, bw, bh), _ in _row_component_boxes(frame.image, _ORANGE[0], _ORANGE[1], _ORANGE[2], row):
        if bx < 120 and bw >= 140 and 40 <= bh <= 130:
            return bx + bw, by + bh // 2
    return None


def _train_by_colour(frame: Frame, tokens: list[OcrToken]) -> Target | None:
    return _teal_by_colour(frame, tokens, "Train", _LABEL_FRAGMENT, R.TRAIN_BUTTON_ROW)


def _teal_by_colour(frame: Frame, tokens: list[OcrToken], name: str, fragment: re.Pattern,
                    row: Box) -> Target | None:
    """The Train button found by its colour instead of its label (the tutorial hand and the
    OCR often hide or truncate "Train"; the clock + HH:MM:SS stays readable). Needs ALL of:
    the Finish button (orange, left) as an anchor; a teal button-sized body to its right on
    the same row; no Finish/Stop/Speedups/gem text and no gem-blue pixels in the body; and
    positive evidence inside the body (a time, a "Tr"/"Trai"/"Train" fragment, or the clock icon
    when the hand hides every character).
    Never returns the Finish button (a different colour, left of the anchor)."""
    anchor = _finish_anchor(frame, tokens, row)
    if anchor is None:
        return None
    anchor_right, anchor_cy = anchor
    pieces = [(box, area) for box, area in _row_component_boxes(frame.image, (80, 100), 90, 100, row)
              if box[0] >= anchor_right + 8 and abs(box[1] + box[3] // 2 - anchor_cy) <= 60]
    if not pieces:
        return None
    # The hand can cut the button into several blobs: grow the biggest one over its neighbours.
    pieces.sort(key=lambda p: -p[1])
    x0, y0, w0, h0 = pieces[0][0]
    x1, y1 = x0 + w0, y0 + h0
    for (bx, by, bw, bh), _ in pieces[1:]:
        if bx <= x1 + 80 and bx + bw >= x0 - 80:
            x0, y0, x1, y1 = min(x0, bx), min(y0, by), max(x1, bx + bw), max(y1, by + bh)
    box = (x0, y0, x1 - x0, y1 - y0)
    if not (140 <= box[2] <= 460 and 40 <= box[3] <= 130) or x1 > 720 or y1 > 1280:
        return None
    if _teal_fraction(frame.image, box) < 0.35:
        return None
    body = box
    seen = tokens_in_box(tokens, body) + ocr_crop(frame.image, body)
    if any(_TRAIN_DENY.search(t.text) for t in seen):
        return None
    if gem_blue_pixels(frame.image, body, margin=0) >= GEM_MIN_PIXELS:
        return None
    evidence = [t for t in seen
                if parse_duration(t.text) is not None
                or _GARBLED_TIME.match(t.text.replace(" ", ""))
                or fragment.match(t.compact)]
    # The hand can hide the label AND the digits; the clock icon at the left of the body is
    # then the evidence (the Speedups / gem-price buttons have none).
    if not evidence and not _clock_icon(frame.image, body):
        return None
    texts = tuple(dict.fromkeys(t.text for t in evidence))  # only vetted text reaches the gate
    return Target("button", name, tuple(int(v) for v in body), frame.id, texts,
                  float(max(t.score for t in evidence)) if evidence else 0.5)


def _find_train_button(frame: Frame, tokens: list[OcrToken]) -> tuple[Target | None, bool]:
    """(target, label_seen). Primary: OCR "Train" on the button. Fallback for the tutorial
    hand hiding that label (taps go through the hand): `_train_by_colour`."""
    seeds = find_text(tokens, r"^train$", R.TRAIN_BUTTON_ROW)
    if seeds:
        target = _button_target(frame, tokens, seeds[0], "Train")
        if target is not None and any(_TRAIN_DENY.search(t) for t in target.texts):
            target = None
        return target, target is not None
    return _train_by_colour(frame, tokens), False


def _quantity(tokens: list[OcrToken]) -> int | None:
    for t in find_text(tokens, r"^\d{1,7}$", R.TRAIN_QTY_BOX):
        return int(t.compact)
    return None


def parse_training_screen(frame: Frame) -> TrainingInfo | None:
    tokens = ocr(frame.image)
    if _training_state(tokens) is not Screen.TRAINING:
        return None
    title = _training_title(frame, tokens)
    costs, shortfall = _parse_costs(frame, tokens)
    train, seen = _find_train_button(frame, tokens)
    duration = None
    if train is not None:
        for text in train.texts:
            duration = parse_duration(text)
            if duration is not None:
                break
    return TrainingInfo(title, _troop_of(title), costs, shortfall, train, duration,
                        _quantity(tokens), seen, find_back_arrow(frame))


def parse_training_in_progress(frame: Frame) -> TrainingProgress | None:
    tokens = ocr(frame.image)
    if _training_state(tokens) is not Screen.TRAINING_IN_PROGRESS:
        return None
    title = _training_title(frame, tokens)
    _, remaining = _training_progress(tokens)
    detail_tok = _first(tokens, r"^training\d", R.TRAIN_PROGRESS_BAR)
    detail = detail_tok.text if detail_tok else ""
    return TrainingProgress(title, _troop_of(title or detail), remaining, detail,
                            find_back_arrow(frame))


# ------------------------------------------------------------ Troop promotion
#
# On the training screen the row of tier hexes (I, II, ...) shows a green arrow on every tier that
# can be promoted and the troop count under it. The orange up-arrow button opens the "Soldier
# Promotion" dialog; its teal "Promotion" button starts it. The orange Finish button (gems) sits
# right beside it and is never produced as a target.

@dataclass(frozen=True)
class TroopTier:
    tier: int  # 1 for I, 2 for II, ...
    count: int | None  # troops of this tier, None if unread
    promotable: bool  # green arrow shown
    hex: Target  # kind "nav", name "troop_tier": selecting it only changes which tier is shown


def _green_arrow(image: np.ndarray, box: Box) -> bool:
    x, y, w, h = box
    hsv = cv2.cvtColor(image[max(0, y):y + h, max(0, x):x + w], cv2.COLOR_BGR2HSV)
    if hsv.size == 0:
        return False
    m = (hsv[..., 0] >= 45) & (hsv[..., 0] <= 80) & (hsv[..., 1] > 130) & (hsv[..., 2] > 150)
    return int(m.sum()) >= 70


def parse_troop_tiers(frame: Frame) -> list[TroopTier]:
    """The visible tier hexes of a training screen, lowest first. Empty if this is not one."""
    tokens = ocr(frame.image)
    if _training_state(tokens) is None:
        return []
    counts = [t for t in find_text(tokens, r"^[\d,.]+[km]?$", R.TIER_COUNT_ROW)]
    out = []
    for i, cx in enumerate(R.TIER_CENTRES_X):
        near = [t for t in counts if abs(t.center[0] - cx) <= 60]
        count = None
        if near:
            count = parse_amount(min(near, key=lambda t: abs(t.center[0] - cx)).text)
            count = int(count) if count is not None else None
        arrow = (cx - 50, R.TIER_HEX_Y + R.TIER_ARROW_BOX_DY[0], 60,
                 R.TIER_ARROW_BOX_DY[1] - R.TIER_ARROW_BOX_DY[0])
        box = (cx - 45, R.TIER_HEX_Y - 45, 90, 90)
        out.append(TroopTier(i + 1, count, _green_arrow(frame.image, arrow),
                             Target("nav", "troop_tier", box, frame.id)))
    return out


def find_promote_button(frame: Frame) -> Target | None:
    """The enabled (orange) up-arrow button of the training screen; None while it is greyed out
    (a promotion or training is already running) or not there."""
    x, y, w, h = R.PROMOTE_BUTTON
    hsv = cv2.cvtColor(frame.image[y:y + h, x:x + w], cv2.COLOR_BGR2HSV)
    orange = (hsv[..., 0] >= 8) & (hsv[..., 0] <= 25) & (hsv[..., 1] > 150) & (hsv[..., 2] > 170)
    if float(orange.mean()) < 0.3:
        return None
    ys, xs = np.nonzero(orange)
    box = (int(x + xs.min()), int(y + ys.min()), int(xs.max() - xs.min() + 1), int(ys.max() - ys.min() + 1))
    if not (40 <= box[2] <= 90 and 40 <= box[3] <= 90):
        return None
    return Target("nav", "troop_promote_arrow", box, frame.id)


@dataclass(frozen=True)
class PromotionInfo:
    costs: list[Requirement]
    shortfall: bool
    quantity: int | None
    duration: timedelta | None
    promote_button: Target | None  # kind "button", name "Promotion"; never Finish
    close_x: Target | None


_PROMO_FRAGMENT = re.compile(r"^pro(m(o(t(i(o(n)?)?)?)?)?)?$", re.IGNORECASE)


def parse_promotion_dialog(frame: Frame) -> PromotionInfo | None:
    tokens = ocr(frame.image)
    if not _has(tokens, r"^soldierpromotion$", R.PROMO_TITLE):
        return None
    costs, shortfall = _parse_costs(frame, tokens, R.PROMO_COSTS)
    button = _teal_by_colour(frame, tokens, "Promotion", _PROMO_FRAGMENT, R.PROMO_BUTTON_ROW)
    duration = None
    if button is not None:
        for text in button.texts:
            duration = parse_duration(text)
            if duration is not None:
                break
    qty = None
    for t in find_text(tokens, r"^\d{1,7}$", R.PROMO_QTY_BOX):
        qty = int(t.compact)
        break
    return PromotionInfo(costs, shortfall, qty, duration, button, find_dialog_close_x(frame))


# ------------------------------------------------------------ Tech Research (Academy tree)
#
# Written from the user's non-native screenshots (tests/fixtures/derived/tech_*.png): the
# geometry is approximate until native captures exist. Targets here are only produced for the
# tech_research task. Never produced: the orange Finish (gem) button, the red "-" cancel button
# of the in-progress bar, the tree's list icon, other tabs.

_TECH_BADGE = re.compile(r"^(?:m[a4]x|(\d{1,2})/(\d{1,2}))$", re.IGNORECASE)


def selected_tab(image: np.ndarray, tokens: list[OcrToken]) -> str | None:
    """Which tree tab is selected ("growth" | "economy" | "battle"), or None. The selected tab
    is cream (low saturation, bright); the others are tan (S ~100). The game remembers the
    last viewed tab, so the tree can open on any of them."""
    found = []
    for tok in find_text(tokens, r"^(growth|economy|battle)$", R.TECH_TABS_ROW):
        px, py = tok.box[0] - 24, tok.center[1] - 4
        if px < 0 or py < 0:
            continue
        hsv = cv2.cvtColor(image[py:py + 8, px:px + 16], cv2.COLOR_BGR2HSV)
        if float(np.median(hsv[..., 1])) < 50 and float(np.median(hsv[..., 2])) > 220:
            found.append(tok.compact)
    return found[0] if len(found) == 1 else None


def _tech_tree_anchor(image: np.ndarray, tokens: list[OcrToken]) -> bool:
    """Title "Tech Research" in the header band, at least two tab labels (Growth among them)
    and exactly one tab selected, whichever it is."""
    if not _has(tokens, r"^techresearch$", R.TECH_TITLE_BAND):
        return False
    tabs = {t.compact for t in find_text(tokens, r"^(growth|economy|battle)$", R.TECH_TABS_ROW)}
    return "growth" in tabs and len(tabs) >= 2 and selected_tab(image, tokens) is not None


TECH_TABS = ("growth", "economy", "battle")  # "Battle" is the third tab (the user calls it War)


def find_tech_tab(frame: Frame, tab: str) -> Target | None:
    """A tree tab (nav "tech_growth_tab" / "tech_economy_tab" / "tech_battle_tab"), offered ONLY
    on a tech-tree screen whose selected tab is a different one (the game opens on the last
    viewed tab). Box = the tab body around its label, clear of the neighbouring tabs."""
    if tab not in TECH_TABS:
        return None
    tokens = ocr(frame.image)
    if not _tech_tree_anchor(frame.image, tokens) or selected_tab(frame.image, tokens) == tab:
        return None
    tok = _first(tokens, rf"^{tab}$", R.TECH_TABS_ROW)
    if tok is None:
        return None
    cx = tok.center[0]
    box = (max(0, cx - 80), 90, 160, 55)
    return Target("nav", f"tech_{tab}_tab", box, frame.id, (tok.text,), float(tok.score))


def find_growth_tab(frame: Frame) -> Target | None:
    return find_tech_tab(frame, "growth")


def _tech_popup_anchor(tokens: list[OcrToken]) -> OcrToken | None:
    """The "Research Cost" caption, plus a "Level:" line or one of the two buttons."""
    cost = _first(tokens, r"^researchcos", R.TECH_POPUP_HEADER)
    if cost is None:
        return None
    if _has(tokens, r"^level") or _has(tokens, r"^finish") or _has(tokens, r"^research$"):
        return cost
    return None


@dataclass(frozen=True)
class TechNode:
    name: str  # first line of the caption under the badge ("" if unread)
    level: int | None  # n of "n/m"; None for MAX
    max_level: int | None
    state: str  # "max" | "locked" | "available" | "partial" (cut off by the tabs / bottom bar)
    box: Box  # hex body
    target: Target | None  # nav "tech_node"; ONLY for state "available"


def _tech_bar_visible(tokens: list[OcrToken]) -> bool:
    return _has(tokens, r"^help$", R.TECH_BAR_AREA)


def find_tech_nodes(frame: Frame) -> list[TechNode]:
    """Hex nodes of the Growth tree, top to bottom then left to right. The level badge (MAX or
    n/m) is the OCR anchor; the hex body sits above it. A node is "locked" when its hex has no
    teal fill (greyed out), "max" when the badge says MAX (or n >= m), "partial" when the hex is
    cut off by the tab row or the bottom bar. Only "available" nodes carry a tap target."""
    tokens = ocr(frame.image)
    if not _tech_tree_anchor(frame.image, tokens):
        return []  # works on whichever tab is selected
    limit = R.TECH_BAR_AREA[1] if _tech_bar_visible(tokens) else R.TECH_TREE_BOTTOM
    hsv = cv2.cvtColor(frame.image, cv2.COLOR_BGR2HSV)
    nodes: list[tuple[tuple[int, int], TechNode]] = []
    badges = [t for t in tokens if _TECH_BADGE.match(t.compact)]
    # The full-frame pass sometimes skips a small "1/3" pill: read the strip above every caption
    # that has no badge yet (captions are the only other text inside the tree card).
    for cap in tokens:
        if (not re.search(r"[a-z]{4}", cap.text, re.IGNORECASE) or cap in badges or cap.box[2] < 60
                or not (R.TECH_TREE_TOP + 20 <= cap.center[1] < limit + 45) or cap.center[0] < 40):
            continue
        if any(abs(b.center[0] - cap.center[0]) <= 70 and 10 <= cap.box[1] - b.box[1] <= 55
               for b in badges):
            continue
        for t in ocr_crop(frame.image, (cap.center[0] - 50, cap.box[1] - 45, 100, 42)):
            if _TECH_BADGE.match(t.compact):
                badges.append(t)
                break
    for badge in badges:
        m = _TECH_BADGE.match(badge.compact)
        if not m or badge.box[2] > 90 or badge.box[3] > 40 or not (
                R.TECH_TREE_TOP <= badge.center[1] <= R.TECH_BAR_AREA[1] + R.TECH_BAR_AREA[3]):
            continue
        cx, top = badge.center[0], badge.box[1]
        hx, hy, hw, hh = (cx + R.TECH_HEX_BODY[0], top + R.TECH_HEX_BODY[1], R.TECH_HEX_BODY[2],
                          R.TECH_HEX_BODY[3])
        names = [t for t in tokens if top + 20 <= t.center[1] <= top + 55
                 and abs(t.center[0] - cx) <= 110 and re.search(r"[a-z]{3}", t.text, re.IGNORECASE)]
        name = min(names, key=lambda t: (t.center[1], abs(t.center[0] - cx))).text if names else ""
        level = max_level = None
        if m.group(1) is not None:
            level, max_level = int(m.group(1)), int(m.group(2))
        box = (hx, hy, hw, hh)
        if level is None or level >= max_level:
            state = "max"
        elif hx < 0 or hx + hw > 720 or hy < R.TECH_TREE_TOP or hy + hh > limit:
            state = "partial"
        else:
            patch = hsv[hy:hy + hh, hx:hx + hw]
            teal = ((patch[..., 0] >= 80) & (patch[..., 0] <= 100) & (patch[..., 1] > 40)
                    & (patch[..., 2] > 100))
            state = "available" if float(teal.mean()) >= 0.10 else "locked"
        target = None
        if state == "available":
            tx, ty, tw, th = R.TECH_NODE_TAP
            target = Target("nav", "tech_node", (cx + tx, top + ty, tw, th), frame.id,
                            (badge.text,), float(badge.score))
        nodes.append(((top // 40, cx), TechNode(name, level, max_level, state, box, target)))
    return [n for _, n in sorted(nodes, key=lambda p: p[0])]


@dataclass(frozen=True)
class ResearchBar:
    name: str
    remaining: timedelta | None  # the countdown on the bar
    help_button: Target | None  # nav "research_help" (teal); NEVER the red "-" cancel button


def parse_research_bar(frame: Frame) -> ResearchBar | None:
    """The bottom bar of the tree while a research runs: node name, countdown and the teal Help
    button. The Help target is the teal button body right of x=400 only, so the red cancel
    button on the left can never be returned; it is refused if Finish/Stop/Speedup/gem text or
    gem-blue pixels touch it."""
    tokens = ocr(frame.image)
    if not _tech_tree_anchor(frame.image, tokens):
        return None
    area = R.TECH_BAR_AREA
    remaining, clock = None, None
    for t in find_text(tokens, r"\d", area):
        d = parse_duration(t.text)
        if d is not None:
            remaining, clock = d, t
            break
    help_tok = next(iter(find_text(tokens, r"^help$", area)), None)
    if help_tok is None and remaining is None:
        return None
    name = ""
    if clock is not None:
        names = [t for t in find_text(tokens, r"[a-z]{4}", area) if 140 <= t.center[0] <= 560
                 and t.center[1] < clock.center[1] - 5]
        if names:
            name = max(names, key=lambda t: t.center[1]).text
    button = None
    if help_tok is not None and help_tok.center[0] >= R.TECH_BAR_HELP_MIN_X:
        body = button_body(frame.image, help_tok.box)
        x, y, w, h = body
        seen = tokens_in_box(tokens, body)
        if (x >= R.TECH_BAR_HELP_MIN_X and 70 <= w <= 260 and 28 <= h <= 90
                and x + w <= 720 and y + h <= 1280
                and _teal_fraction(frame.image, body) >= 0.35
                and not any(_TRAIN_DENY.search(t.text) for t in seen)
                and gem_blue_pixels(frame.image, body, margin=0) < GEM_MIN_PIXELS):
            button = Target("nav", "research_help", tuple(int(v) for v in body), frame.id,
                            ("Help",), float(help_tok.score))
    return ResearchBar(name, remaining, button)


@dataclass(frozen=True)
class TechPopup:
    title: str
    costs: list[Requirement]  # food / wood / stone / iron / gold as have/need (name "")
    shortfall: bool  # any cost short or shown in red
    research_button: Target | None  # kind "button", name "Research"; never Finish
    duration: timedelta | None  # the clock time on the Research button
    finish_seen: bool  # informational only: Finish (gems) is never returned
    close_x: Target | None


_RESEARCH_FRAGMENT = re.compile(r"^re(s(e(a(r(c(h)?)?)?)?)?)?$", re.IGNORECASE)


def parse_tech_popup(frame: Frame) -> TechPopup | None:
    """Parse a node popup. The Research button is the teal body bearing the label "Research",
    or (label hidden by the tutorial hand) found by colour to the right of the orange Finish
    button with the clock/time as evidence; it is None when no teal button is visible (greyed
    out, locked) or Finish/gem text or gem-blue pixels touch it."""
    tokens = ocr(frame.image)
    hdr = _tech_popup_anchor(tokens)
    if hdr is None:
        return None
    # The popup is centred vertically, so the title row moves with its height: it is the big
    # text between the top of the screen and the "Level:" line (the description lies below).
    level = _first(tokens, r"^level", R.TECH_POPUP_HEADER) or _first(tokens, r"^level")
    ty1 = level.center[1] - 150 if level is not None else R.TECH_POPUP_TITLE[1] + R.TECH_POPUP_TITLE[3]
    band = (R.TECH_POPUP_TITLE[0], 120, R.TECH_POPUP_TITLE[2], max(60, ty1 - 120))
    title_toks = [t for t in tokens if _inside_box(t.center, band)
                  and re.search(r"[a-z]{3}", t.text, re.IGNORECASE)]
    if title_toks:
        title = max(title_toks, key=lambda t: t.box[2] * t.box[3]).text
    else:
        found = [t for t in ocr_crop(frame.image, band) if re.search(r"[a-z]{3}", t.text, re.IGNORECASE)]
        title = max(found, key=lambda t: t.box[2] * t.box[3]).text if found else ""
    cost_region = (40, hdr.center[1] + 10, 640, 230)
    costs, shortfall = _parse_costs(frame, tokens, cost_region)

    below = (0, hdr.center[1] + 120, 720, 1280 - hdr.center[1] - 120)
    finish = _first(tokens, r"^finish", below)
    original = _first(tokens, r"^original", below)
    button = None
    seed = next((t for t in find_text(tokens, r"^research$", below) if t.center[0] >= 330), None)
    if seed is not None:
        button = _button_target(frame, tokens, seed, "Research")
        if button is not None and (any(_TRAIN_DENY.search(t) for t in button.texts)
                                   or _teal_fraction(frame.image, button.box) < 0.35):
            button = None
    else:
        anchor_y = (finish.center[1] if finish else
                    original.center[1] + 68 if original else None)
        if anchor_y is not None and 100 <= anchor_y <= 1200:
            button = _teal_by_colour(frame, tokens, "Research", _RESEARCH_FRAGMENT,
                                     (0, anchor_y - 60, 720, 170))
    duration = None
    if button is not None:
        for text in button.texts:
            duration = parse_duration(text)
            if duration is not None:
                break
    return TechPopup(title, costs, shortfall, button, duration, finish is not None,
                     find_dialog_close_x(frame))


def parse_research_hex(frame: Frame) -> Target | None:
    """The 'Research' hex of the Academy's floating Details / Upgrade / Research menu, for the
    tech_research task only (nav "menu_research_hex"). Same rules as parse_upgrade_hex: the box is
    the hex body above the OCR label "Research" (the hand may hide the hex, never its label),
    the Details + Upgrade labels must be on the same menu, Research must be the right-most of
    them, and the box is refused if it touches another label or hex or leaves the screen."""
    tokens = ocr(frame.image)
    pair = _upgrade_menu_labels(tokens)
    if pair is None:
        return None
    det, up = pair
    for res in find_text(tokens, r"^research$", R.BUILDING_MENU_AREA):
        if abs(res.center[1] - up.center[1]) > 60 or res.center[0] - up.center[0] < 60:
            continue
        box = _hex_zone(res, MENU_HEX)
        x, y, w, h = box
        if x < 0 or y < 0 or x + w > 720 or y + h > 1280 or boxes_overlap(box, res.box):
            return None
        for o in find_text(tokens, r"^[a-z]{3,12}$", R.BUILDING_MENU_AREA):
            if o is res or abs(o.center[1] - res.center[1]) > 70:
                continue
            if boxes_overlap(box, o.box) or boxes_overlap(box, _hex_zone(o, 90)):
                return None
        return Target("nav", "menu_research_hex", tuple(int(v) for v in box), frame.id,
                      (res.text,), float(res.score))
    return None


def tree_moved(before: Frame, after: Frame, min_diff: float = 4.0) -> bool:
    """True when the tree card scrolled between two frames (mean absolute grey difference of the
    card area); used to verify a swipe did something. Pure pixels, no OCR."""
    x, y, w, h = 0, R.TECH_TREE_TOP, 720, R.TECH_BAR_AREA[1] - R.TECH_TREE_TOP
    a = cv2.cvtColor(before.image[y:y + h, x:x + w], cv2.COLOR_BGR2GRAY)
    b = cv2.cvtColor(after.image[y:y + h, x:x + w], cv2.COLOR_BGR2GRAY)
    return float(cv2.absdiff(a, b).mean()) >= min_diff


@dataclass(frozen=True)
class TechRow:
    state: str  # "idle" | "completed" | "busy" | "unknown"
    label: str
    remaining: timedelta | None
    arrow: Target | None  # nav "queue_arrow"
    check: Target | None  # Completed rows only: nav "queue_check"


TECH_RESEARCH = (r"techresearch$", ())


def parse_tech_row(frame: Frame) -> TechRow | None:
    """The single row of the growth panel's Tech Research group (None if the group is absent)."""
    rows = parse_section(frame, TECH_RESEARCH)
    if not rows:
        return None
    r = rows[0]
    check = _find_check_hex(frame, ocr(frame.image), r) if r.state == "completed" else None
    return TechRow(r.state, r.label, r.remaining, r.arrow, check)


# ------------------------------------------------------------ House-style sheet: furniture Upgrade

_PERCENT = re.compile(r"^\d{1,3}%$")


def parse_furniture_upgrade(frame: Frame) -> Target | None:
    """The body 'Upgrade' button of a furniture item on a building info sheet that has NO teal
    header Upgrade (nav "furniture_upgrade", construction only). Offered only when ALL hold:
    (a) the header row (a "<Building> Lv. N" title) shows a "%" progress bar at its right end and
    no teal header button, (b) the body button is TEAL (a grey one is unavailable: never offered),
    (c) its cost reads have >= need with no red digits, (d) no Finish/Stop/Speedup/gem word or
    gem-blue pixels touch it. Sheets with a teal header Upgrade (Mill, Defense Tower) never
    qualify: the header button stays their only target."""
    tokens = ocr(frame.image)
    if len({t.compact for t in find_text(tokens, _NAV_LABELS, R.BOTTOM_NAV)}) >= 3:
        return None  # the plain city, not a sheet
    if _building_info_header(frame.image, tokens) is not None:
        return None  # a teal header Upgrade exists: that one is the target
    lvs = find_text(tokens, r"lv\.?\d*$", R.BUILDING_INFO_TITLE)
    if not lvs:
        return None
    cy = lvs[0].center[1]
    # The progress bar is recognised by its "NN%" text (any fill 0..100) or, when OCR misses the
    # text on a green fill, by its shape: a grey/green rounded bar at the header's right end.
    if _house_percent(tokens, cy) is None and not _header_bar(frame.image, cy):
        return None
    seed = next((t for t in find_text(tokens, r"^upgrade$") if t.center[1] > cy + 60
                 and t.center[0] >= R.BUILDING_INFO_BUTTON_X0), None)
    if seed is None:
        return None
    body = button_body(frame.image, seed.box)
    x, y, w, h = body
    if not (110 <= w <= 230 and 45 <= h <= 110) or x < R.BUILDING_INFO_BUTTON_X0 or x + w > 720:
        return None
    if _teal_fraction(frame.image, body) < 0.35:
        return None
    seen = tokens_in_box(tokens, body)
    if not any(re.match(_COST_TOKEN, t.compact) for t in seen):
        # the full-frame pass sometimes drops the cost line (seen live on a partly filled bar):
        # read the button alone
        seen = seen + ocr_crop(frame.image, body)
    if any(_TRAIN_DENY.search(t.text) or _FORBIDDEN_IN_BODY.search(t.text) for t in seen):
        return None
    if gem_blue_pixels(frame.image, body, margin=0) >= GEM_MIN_PIXELS:
        return None
    cost = next((t for t in seen if re.match(_COST_TOKEN, t.compact)), None)
    if cost is None:
        return None
    a, b = cost.compact.split("/", 1)
    have, need = parse_amount(a), parse_amount(b)
    if have is None or need is None or have < need or _red_text(frame.image, cost.box):
        return None
    return Target("nav", "furniture_upgrade", tuple(int(v) for v in body), frame.id, ("Upgrade",),
                  float(seed.score))


def _house_percent(tokens: list[OcrToken], cy: int) -> int | None:
    for t in tokens:
        if (_PERCENT.match(t.compact) and t.box[0] >= R.BUILDING_INFO_BUTTON_X0
                and abs(t.center[1] - cy) <= 30):
            value = int(t.compact[:-1])
            if value <= 100:
                return value
    return None


def _header_bar(image: np.ndarray, cy: int) -> bool:
    """True if the header row's right end holds the house progress bar: its pixels are almost all
    the bar's grey (empty part) or green (filled part), whatever the fill. A teal Upgrade button
    or the plain sheet background never matches."""
    y0 = max(0, cy - 10)
    region = image[y0:cy + 10, 526:696]
    if region.size == 0:
        return False
    grey = (np.abs(region.astype(int) - np.array([77, 91, 100])).max(axis=2) <= 18)
    hsv = cv2.cvtColor(region, cv2.COLOR_BGR2HSV)
    green = (hsv[..., 0] >= 60) & (hsv[..., 0] <= 79) & (hsv[..., 1] > 120) & (hsv[..., 2] > 120)
    return float((grey | green).mean()) >= 0.6


def house_progress(frame: Frame) -> int | None:
    """The house sheet's progress percentage (0..100) read from the header bar, or None."""
    tokens = ocr(frame.image)
    lvs = find_text(tokens, r"lv\.?\d*$", R.BUILDING_INFO_TITLE)
    if not lvs:
        return None
    return _house_percent(tokens, lvs[0].center[1])


def furniture_upgrade_seconds(frame: Frame) -> int | None:
    """Seconds of the sheet's "Time" row (e.g. "60s", "2m"), or None."""
    tokens = ocr(frame.image)
    label = _first(tokens, r"^time$")
    if label is None:
        return None
    for t in tokens:
        if t is label or abs(t.center[1] - label.center[1]) > 14 or t.box[0] <= label.box[0]:
            continue
        m = re.fullmatch(r"(\d{1,3})([sm])", t.compact)
        if m:
            return int(m.group(1)) * (60 if m.group(2) == "m" else 1)
    return None
