"""Screen regions (x, y, w, h) in native 720x1280 portrait pixels.

These constants only RESTRICT where vision.py / screens.py look. A Target must always
come from something detected in the frame (OCR text or template), never from these
numbers alone. Values were measured on tests/fixtures/*.png.
"""
from __future__ import annotations

from .model import Box

SCREEN_W, SCREEN_H = 720, 1280

# --- Home screen -----------------------------------------------------------------
HUD_TOP: Box = (0, 0, 720, 100)  # animated: timers, population, resources, gems
HUD_GEM: Box = (586, 4, 126, 52)  # orange cart + blue gem pile + balance (top right)
BOTTOM_NAV: Box = (0, 1175, 720, 105)  # Conquest / Heroes / Backpack / Shop / Alliance / World
CHAT_TICKER: Box = (0, 1095, 720, 80)  # player chat: never trust text here
# Left-edge growth-panel tab. Closed: arrow points right at ~(15,548). Open: the tab sits
# on the panel's right edge at ~(463,550) and the arrow points left.
PANEL_TAB_CLOSED_SEARCH: Box = (0, 470, 60, 150)
PANEL_TAB_OPEN_SEARCH: Box = (430, 470, 60, 150)
PANEL_TAB_HALF_HEIGHT = 50  # the tab body extends this far above/below its arrow glyph

# --- Growth panel (open) ---------------------------------------------------------
PANEL_AREA: Box = (0, 235, 450, 630)
PANEL_TABS_ROW: Box = (10, 240, 430, 60)  # Town / Wilderness / Daily
PANEL_ARROW_COLUMN: Box = (370, 300, 70, 560)  # teal hex arrows sit at x ~ 384..426
PANEL_ROW_TEXT_X = (60, 380)  # x range of row labels/timers (excludes icon and arrow)
PANEL_HEADER_MAX_X = 110  # section headers are left aligned; row labels are centred

# --- Dialogs (Upgrade, Get More, Auto-Join) --------------------------------------
DIALOG_CLOSE_SEARCH: Box = (540, 40, 180, 420)  # white X in the tan title bar, top right
BACK_ARROW_SEARCH: Box = (0, 0, 120, 100)  # teal back arrow, top left of full screens
DIALOG_CENTRAL: Box = (60, 300, 600, 600)  # where "logged in elsewhere"-type messages sit
DISCONNECT_BUTTON_ROW: Box = (20, 700, 680, 200)  # Contact Us (left) / Reconnect (right), "Tips" dialog

AUTO_JOIN_TITLE: Box = (150, 100, 420, 90)
AUTO_JOIN_STATUS: Box = (30, 180, 660, 90)  # "time remaining" and "Current Position" lines
AUTO_JOIN_BUTTONS: Box = (40, 1030, 640, 130)  # grey/orange Stop (left), teal Enable/Restart (right)

UPGRADE_REQUIREMENTS_X = (30, 700)  # requirement rows span the dialog width
UPGRADE_TICK_X = (430, 130)  # (x, w) strip where the green tick sits on a requirement row
UPGRADE_FALLBACK_ROW: Box = (0, 1120, 720, 160)  # where Finish / Upgrade really sit (y ~1165-1250)
UPGRADE_BUTTON_ROW: Box = (0, 880, 720, 220)  # Finish (left, orange, gem) / Upgrade (right, teal)

# Building info sheet (bottom of screen after the queue arrow): its header line holds the
# "<Building> Lv. N" title and the teal Upgrade button at the right. Sheet height varies.
BUILDING_INFO_HEADER: Box = (380, 330, 340, 760)
BUILDING_INFO_TITLE: Box = (0, 330, 450, 760)  # the "<Building> Lv. N" title tokens (left of the button)
BUILDING_INFO_BUTTON_X0 = 440  # the header Upgrade button sits right of this x

GET_MORE_BOTTOM: Box = (0, 850, 720, 300)  # Replenish All

# --- Alliance / War --------------------------------------------------------------
HEADER_BAND: Box = (0, 0, 720, 90)  # screen title next to the back arrow
ALLIANCE_TILES: Box = (20, 610, 680, 540)  # War / Chests / Territory / Battle / ... grid
WAR_TILE_SEARCH: Box = (20, 610, 340, 140)  # first tile of the grid, top left
WAR_TABS_ROW: Box = (0, 80, 720, 90)  # Rally / Solo / Events
WAR_AUTO_JOIN_BUTTON: Box = (200, 1170, 320, 100)  # big teal button at the bottom
WAR_AUTO_JOIN_TIME: Box = (200, 1100, 320, 90)  # HH:MM:SS (with clock icon) above the running button

# --- Troop training (NO native captures yet: validated only on tests/fixtures/derived/) ----
# Deliberately broad; every target is still located relative to OCR tokens detected in the frame.
# The building the game just moved the camera to (after a queue-arrow / tick tap) sits at the
# screen centre; measured on building_bubble_*_native.png (body y ~470-650, bubble + hand above y 500).
CAMERA_BUILDING_BOX: Box = (280, 510, 120, 110)
BUILDING_MENU_AREA: Box = (0, 150, 720, 1000)  # floating Details / Upgrade / Train hex menu (city)
TRAIN_HEADER: Box = (0, 0, 720, 110)  # training screen title ("Veteran Infantry") + back arrow
TRAIN_TABS_ROW: Box = (0, 1120, 720, 160)  # bottom tabs Barracks / Stable / Range
TRAIN_COSTS: Box = (0, 700, 720, 260)  # food / wood / stone / iron "have/need" cells
TRAIN_QTY_BOX: Box = (440, 900, 190, 90)  # quantity number next to the slider
TRAIN_BUTTON_ROW: Box = (0, 960, 720, 200)  # Finish (left, orange) / Train or Speedups (right, teal)
# Troop promotion (native 720x1280 captures, tests/fixtures/promotion/)
TIER_CENTRES_X = (97, 230, 363, 496, 629)  # the five visible tier hexes of the training screen
TIER_HEX_Y = 700  # hex centre
TIER_ARROW_BOX_DY = (-78, -22)  # green "can promote" arrow: y offset range above the hex centre
TIER_COUNT_ROW: Box = (0, 765, 720, 45)  # troop counts under the hexes
PROMOTE_BUTTON: Box = (610, 515, 80, 80)  # orange up-arrow button right of the model (greyed while promoting)
PROMO_TITLE: Box = (0, 250, 720, 90)  # "Soldier Promotion" bar of the dialog
PROMO_COSTS: Box = (0, 570, 720, 130)  # food / wood / stone / iron have/need cells in the dialog
PROMO_QTY_BOX: Box = (480, 735, 190, 80)  # quantity next to the slider
PROMO_BUTTON_ROW: Box = (30, 845, 660, 120)  # Finish (left, orange, gems) / Promotion (right, teal)
TRAIN_PROGRESS_BAR: Box = (0, 820, 720, 170)  # "Training  01:27:33" bar + "Training 220 ..." line

# --- World map (bottom-right nav shows "Town" instead of "World") ----------------------
WORLD_NAV_TOWN: Box = (520, 1175, 200, 105)

# --- Tech Research (Academy tree) -- derived fixtures only (tests/fixtures/derived/tech_*.png) ---
# Scaled from the user's non-native screenshots: approximate until native captures exist.
TECH_TITLE_BAND: Box = (0, 0, 720, 90)  # "Tech Research" next to the back arrow
TECH_TABS_ROW: Box = (0, 85, 720, 70)  # Growth / Economy / Battle tabs (the selected one is cream)
TECH_TREE_TOP = 165  # the tree card starts below the tabs; nodes cut off above this are not offered
TECH_TREE_BOTTOM = 1205  # ... and below this (or above the in-progress bar when it shows)
TECH_BAR_AREA: Box = (0, 1060, 720, 220)  # research-in-progress bar: name, countdown, Help, red "-"
TECH_BAR_HELP_MIN_X = 400  # the Help button sits right of this x (the red "-" cancel is at the left)
TECH_POPUP_HEADER: Box = (0, 550, 720, 300)  # "Research Cost" caption of the node popup
TECH_POPUP_TITLE: Box = (110, 205, 470, 95)  # the node name in the popup's tan title bar (left of the X)
# Hex geometry relative to the level badge's text box (centre x, top y): the hex body spans
# 112 px and ends just below the badge; the tap box is its centre.
TECH_HEX_HALF_W = 48
TECH_HEX_ABOVE_BADGE = 102
TECH_HEX_BODY: Box = (-48, -102, 96, 90)  # offsets from (badge cx, badge top)
TECH_NODE_TAP: Box = (-32, -82, 64, 64)
# The one fixed swipe: finger drags UP inside the tree card (x between nodes, well above the
# bottom bar and the bottom nav), which scrolls the tree to show lower nodes.
TECH_SWIPE_FROM = (250, 1000)
TECH_SWIPE_TO = (250, 450)
TECH_SWIPE_JITTER = 18  # +-px applied to each coordinate (still inside the tree card)
TECH_SWIPE_MS = 450
