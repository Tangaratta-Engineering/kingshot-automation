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
    OcrToken,
    boxes_overlap,
    button_body,
    find_text,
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
    TRAINING_IN_PROGRESS = "training_in_progress"  # same screen, "Training" bar + Speedups
    WORLD_MAP = "world_map"  # world map: bottom-right nav shows "Town" (not "World")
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


def _building_info_header(tokens: list[OcrToken]) -> OcrToken | None:
    """The sheet's teal "Upgrade" button token: right of a "<Building> Lv. N" title on the
    same line, and no home bottom-nav (the sheet covers it)."""
    if len({t.compact for t in find_text(tokens, _NAV_LABELS, R.BOTTOM_NAV)}) >= 3:
        return None
    for up in find_text(tokens, r"^upgrade$", R.BUILDING_INFO_HEADER):
        if any(t.center[0] < up.box[0] and abs(t.center[1] - up.center[1]) <= 30
               for t in find_text(tokens, r"lv\.?\d*$")):
            return up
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


def _training_costs(tokens: list[OcrToken]) -> list[OcrToken]:
    return find_text(tokens, _COST_TOKEN, R.TRAIN_COSTS)


def _training_progress(tokens: list[OcrToken]) -> tuple[OcrToken | None, timedelta | None]:
    """The "Training  01:27:33" bar token and its countdown (None if not both visible)."""
    for bar in find_text(tokens, r"^training$", R.TRAIN_PROGRESS_BAR):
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

    training = _training_state(tokens)
    if training is not None:
        return training

    menu = _building_menu_anchor(tokens)
    if menu is not None and (menu[2] or _building_info_header(tokens) is None):
        return Screen.BUILDING_MENU

    if _building_info_header(tokens) is not None:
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
_BUSY_WORD = re.compile(r"(upgrad|train|research|build)ing", re.IGNORECASE)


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
    teal Upgrade button in the sheet header is returned; other buttons (Equipped, ...) are
    ignored."""
    tokens = ocr(frame.image)
    up = _building_info_header(tokens)
    if up is None:
        return None
    title = " ".join(t.text for t in sorted(
        (t for t in tokens if t.center[0] < up.box[0] and abs(t.center[1] - up.center[1]) <= 30),
        key=lambda t: t.box[0]))
    return BuildingInfo(title, _button_target(frame, tokens, up, "Upgrade"))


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


TROOPS_TRAINING = (r"troopstraining$", (r"techresearch$",))


def _troop_of(text: str) -> str:
    c = re.sub(r"\s+", "", text).lower()
    for key, name in (("infan", "infantry"), ("cava", "cavalry"), ("arche", "archer")):
        if key in c:
            return name
    return "unknown"


def parse_troop_rows(frame: Frame) -> list[TroopRow]:
    """Infantry / Cavalry / Archer rows of the growth panel's Troops Training group."""
    return [TroopRow(r.index, _troop_of(r.label), r.state, r.label, r.remaining, r.arrow)
            for r in parse_section(frame, TROOPS_TRAINING)]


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


def _parse_costs(frame: Frame, tokens: list[OcrToken]) -> tuple[list[Requirement], bool]:
    costs, short = [], False
    for t in sorted(_training_costs(tokens), key=lambda t: (t.center[1] // 30, t.box[0])):
        a, b = t.text.replace(" ", "").split("/", 1)
        have, need = parse_amount(a), parse_amount(b)
        ok = have is not None and need is not None and have >= need
        short = short or (have is not None and need is not None and have < need) \
            or _red_text(frame.image, t.box)
        costs.append(Requirement("", have, need, ok))
    # OCR may split or garble a red cost ("1.2K/26,40O"): any digit token with red text in the
    # cost area also counts, whether or not it parsed as have/need.
    if not short:
        short = any(_red_text(frame.image, t.box) for t in find_text(tokens, r"\d", R.TRAIN_COSTS))
    return costs, short


def _teal_fraction(image: np.ndarray, box: Box) -> float:
    x, y, w, h = box
    hsv = cv2.cvtColor(image[y:y + h, x:x + w], cv2.COLOR_BGR2HSV)
    if hsv.size == 0:
        return 0.0
    m = (hsv[..., 0] >= 80) & (hsv[..., 0] <= 100) & (hsv[..., 1] > 90) & (hsv[..., 2] > 100)
    return float(m.mean())


def _find_train_button(frame: Frame, tokens: list[OcrToken]) -> tuple[Target | None, bool]:
    """(target, label_seen). Primary: OCR "Train" on the button. Fallback for the tutorial
    hand hiding that label (taps go through the hand): a teal body in the button row, RIGHT of
    a "Finish" token on the same row, holding a clock-like text (a parseable or half-covered
    HH:MM:SS) and no Finish/Stop/Speedups/gem text. Never returns the Finish button."""
    row = R.TRAIN_BUTTON_ROW
    seeds = find_text(tokens, r"^train$", row)
    if seeds:
        target = _button_target(frame, tokens, seeds[0], "Train")
        if target is not None and any(_TRAIN_DENY.search(t) for t in target.texts):
            target = None
        return target, target is not None
    finish = _first(tokens, r"^finish", row)
    if finish is None:
        return None, False
    finish_right = finish.box[0] + finish.box[2]
    for tok in find_text(tokens, r"\d|:", row):
        if tok.center[0] < finish_right + 40 or abs(tok.center[1] - finish.center[1]) > 70:
            continue
        if parse_duration(tok.text) is None and not _GARBLED_TIME.match(tok.text.replace(" ", "")):
            continue
        body = button_body(frame.image, tok.box)
        bx, by, bw, bh = body
        if bx <= finish_right or not (140 <= bw <= 460 and 40 <= bh <= 130):
            continue
        if bx < 0 or by < 0 or bx + bw > 720 or by + bh > 1280:
            continue
        if _teal_fraction(frame.image, body) < 0.35:
            continue
        if any(_TRAIN_DENY.search(t.text) for t in tokens_in_box(tokens, body)):
            continue
        return _target(frame, "button", "Train", body, tokens, tok.score), False
    return None, False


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
