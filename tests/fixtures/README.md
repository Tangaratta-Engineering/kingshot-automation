# Test fixtures

Native 720x1280 BlueStacks captures (copied, not moved, from `screenshots/`). Never edit them;
tests and `tools/cut_templates.py` depend on exact pixels.

| Fixture | Source file | Shows |
|---|---|---|
| `home.png` | `20261203-191720-home_screen.png` | Home (city) in day lighting, growth panel closed (tab with red dot at left edge), bottom nav, HUD gem balance top right |
| `home_panel_closed.png` | `20261203-191908-sidepanel_closed.png` | Home in night lighting, panel closed |
| `home_panel_open.png` | `20261203-191858-sidepanel_open.png` | Growth panel open: Building Queue (Embassy 02:29:13 busy, queue 2 `Idle(00:53:37 Remaining)`), Troops Training, Tech Research |
| `queue_panel_one_idle.png` | `20261203-191943-queue.png` | Same panel a few minutes later (02:28:28 busy, idle window 00:52:52) |
| `alliance.png` | `20261203-192110-alliance_screen.png` | Alliance screen: War / Chests / Territory ... tile grid (War label is mis-OCRed) |
| `war_rally.png` | `20261203-192122-alliance_screen_war.png` | War screen, Rally tab, big teal Auto-Join button at the bottom |
| `auto_join_locked.png` | `20261203-192136-alliance_screen_war_auto_join.png` | Auto-Join dialog before enabling: time remaining / position `Locked`, grey Stop, teal Enable |
| `auto_join_running.png` | `20261203-192424-alliance_screen_war_auto_join_post_enable.png` | Auto-Join dialog running: `07:59:48`, `No. 19`, orange Stop, teal Restart |
| `building_info_sheet.png` | `logs/shots/20261203-200118-construction-slot1-unknown.png` | Building info sheet after tapping a queue arrow (Defense Tower Lv. 9, teal Upgrade top right, grey Equipped) |
| `war_rally_auto_joining.png` | `logs/shots/20261203-200151-294640-LIVE-back_arrow.png` | War screen with Auto-Join running: `Auto-joining...` button, `07:22:22` above it (carries a green gate overlay over the title) |

## Missing fixtures (tests skip until these exist, native 720x1280, via `python kingshot.py shot <name>`)

`upgrade_screen.png`, `get_more_dialog.png`, `queue_both_busy.png`, `queue_both_idle.png`,
`queue_locked.png`, `prerequisite_blocked.png`, `disconnected.png`, `finish_button_gem.png`
(an Upgrade screen where the orange Finish button with its gem price is visible).

`user_screenshots/upgrade_screen.png` and `replenish resources.png` are cropped/scaled by the
user (~687 px wide): they were used only to learn layout and wording, never as fixtures.

## World map fixtures (native, copied from `logs/shots/`)

| Fixture | Source file | Shows |
|---|---|---|
| `world_map.png` | `20261203-211025-construction-aborted.png` | World map (clean): bottom-right nav reads `Town` (it reads `World` in the city), `Marching 1/2` panel upper left, `#2646 X:981 Y:1022` near the bottom |
| `world_map_annotated.png` | `20261203-211005-724107-LIVE-panel_open_tab.png` | Same screen carrying the gate's green annotation overlay (text top-left, green box on the left tab) |

## Derived fixtures (`derived/`, NOT native)

`derived/building_menu_train.png`, `derived/training_screen_hand.png` and
`derived/training_in_progress.png` are built by `tools/make_derived_fixtures.py` from the user's
cropped images (approximate geometry). They stand in for the missing native captures below
for parser/sequence tests only; see `derived/README.md`.

## Missing NATIVE fixtures to capture for troop training (`python kingshot.py shot <name>`)

`building_menu_train.png` (floating Details/Upgrade/Train menu), `training_screen.png` (training
screen, no tutorial hand), `training_screen_hand.png` (with the tutorial hand),
`training_in_progress.png`, `training_shortfall.png` (training screen with red cost numbers),
`troop_rows_completed.png` (growth panel with a Completed troop row),
`troop_rows_all_busy.png`. `tests/test_training_screens.py` has a test per name that skips until
the file exists.

## Real training-screen fixtures (native, from the first live test run)

| Fixture | Source | Shows |
|---|---|---|
| `training_screen_hand_native.png` | `logs/shots/20261203-215329-training-archer-abort.png` | Veteran Archer training screen: costs all met, quantity max, tutorial hand over the `Train` label of the teal button (clock `01:27:37` visible), orange Finish with gem price 1,169 on the left |
| `training_screen_hand_native_b.png` | `logs/shots/20261203-215330-973903-REFUSED-nav_back_arrow.png` | Same screen a moment later, hand in another spot, with the gate's red REFUSED overlay text top-left |
| `building_menu_native_annotated.png` | `logs/shots/20261203-215325-241662-LIVE-Train.png` | Floating Details / Upgrade / Train menu beside the Range, tutorial hand on the Train hex, with the gate's green box and `LIVE Train` overlay |
| `training_screen_hand_native_c.png` | live capture (unattended run) | Same Veteran Archer screen, hand now covers BOTH the `Train` label and the time digits; only the clock icon and the teal body stay visible. `_train_by_colour` accepts the clock icon as evidence; duration is None |
| `building_info_sheet_hand_mill.png` | live capture (unattended run) | Building info sheet `Mill Lv. 9` (header row y~536), hand over the teal header `Upgrade` (label unreadable). Below it a GREY `Upgrade` (`145.7K/480`, Workbench furniture) which must NEVER be tapped; only the teal header button beside the title is the building's Upgrade |
| `upgrade_screen_hand_mill_native.png` | live capture (unattended run) | Upgrade requirements screen for `Mill Lv. 9`, all ticks green, orange Finish (gem 168, FORBIDDEN) left, teal button right (clock + `00:12:33`) with the hand over its `Upgrade` label (OCR `Upg`) |
| `panel_troops_completed_native.png` | live capture (annotated: small green gate box on the side tab, ignore) | Growth panel, Town tab: Infantry and Cavalry rows `Completed` with a green-teal TICK hexagon (hue ~79, with red dot) at x~405 instead of the teal arrow hex; Archer busy `01:15:44` with the normal arrow; Tech Research Idle |
| `building_menu_infirmary_hand_native.png` | live capture (unattended run) | Floating Details / Upgrade / Heal hex menu beside the Infirmary (title chip Lv 10), tutorial hand on the Upgrade hex (its label `Upgrade` stays readable). No bottom sheet |
| `disconnected_logged_in_elsewhere.png` | live capture (unattended run) | The `Tips` dialog 'The account has been logged in on another device. Please sign in again on this device.' over the blurred city; buttons `Contact Us` (left, NEVER tap) and teal `Reconnect` (right, box ~(369,759,304,82)). Used for the reconnect parser and gate tests |
| `building_bubble_stable_after_arrow_native.png` | live capture | City view right after the construction queue-arrow tap: the Stable (Lv 11) at the screen centre, white troop bubble above it, tutorial hand on the bubble, no menu/sheet (classified HOME) |
| `building_bubble_barracks_after_tick_native.png` | live capture | City view right after the Completed tick on Infantry: the Barracks with a bubble ('z') and the hand on it, no menu |

## House-style sheet

`house_sheet_furniture_native.png` (live capture): `House 4 Lv. 4` info sheet with a grey `0%` bar at the header's right, NO teal header Upgrade, furniture `Bunk Bed` with a teal Upgrade (wood `72.3K/100`), `Time 60s`, furniture grid below. Covered by `tests/test_furniture.py` together with `building_info_sheet_hand_mill.png` (grey Workbench Upgrade, never tapped).

`house_sheet_furniture_20pct_native.png` (live capture, 2026-12-04 18:22): `House 7 Lv. 4` info sheet with a GREEN partly filled `20%` bar, NO teal header Upgrade, `Bunk Bed` Upgrade (wood `977.3K/100`), `Time 60s`. The full-frame OCR drops the cost line on this frame (the parser re-reads the button alone), which is why the old parser returned UNKNOWN. Covered by `tests/test_furniture.py`; the 50/99/100% variants there are synthetic repaints of this image.

## Tech Research fixtures

Native (user captures, 2026-12-04): `tech_panel_idle_native.png` (row Idle), `tech_panel_busy_native.png` (row `Camp Expansion III` 00:27:43), `tech_popup_blocked_native.png` (`Ward Expansion III`: costs met, requirement `Academy Lv. 12` with a red X and a teal **Go** button, no Research / Finish, `Time:00:37:10`), `tech_popup_available_native.png` (`Wood Gathering I`: Finish 9 gems FORBIDDEN, teal Research 00:00:37), `tech_tree_top_native.png` (Growth, six MAX nodes), `tech_tree_scrolled_native.png` (Growth tier III: Ward / Camp / Tool Enhancement available, Bandaging / Trainer locked grey), `tech_tree_economy_in_progress_native.png` (ECONOMY tab, bar: `Wood Gathering I`, 00:00:27, red "-" cancel, teal Help). The Economy capture is also the native fixture for Economy node detection (five 1/3 and 2/3 nodes). There is NO native Battle-tab capture yet (tests use a recoloured synthetic of the Economy capture); take `tech_tree_battle` (top of the Battle tab) and `tech_tree_battle_scrolled`. Still missing natively: Academy menu without the hand, a Completed Tech Research row, a short-cost popup, and the Get More dialog shown after tapping Research on a short cost (take `tech_popup_short` and `tech_get_more_research`). Until then `tests/test_tech_native.py` builds the short-cost popup in memory by recolouring the first cost line of `tech_popup_available_native.png` red, and uses `derived/get_more_replenish.png` for the dialog (layout only: it is the construction Get More, not a native research one).

Derived (layout-only, NOT native) from the user's screenshots `user_screenshots/Tech_Research*.png` by `tools/make_tech_fixtures.py` (cropped to the game area, resized to 720x1280; see `derived/README.md`): `derived/tech_panel_idle.png`, `derived/tech_academy_menu.png`, `derived/tech_tree.png`, `derived/tech_node_popup.png`, `derived/tech_tree_in_progress.png`. `tests/test_tech_screens.py` runs on them and the tests that need a native capture skip until it exists.

### Native captures to take for Tech Research (`python kingshot.py shot <name>`, copy to `tests/fixtures/<name>.png`)

```
tech_panel_idle        # growth panel open, Tech Research row Idle (and tech_row_busy: row with the countdown)
tech_row_completed     # panel with a Completed Tech Research row (does it show a tick like troops?)
tech_academy_menu      # Academy hex menu Details / Upgrade / Research, no tutorial hand
tech_academy_menu_hand # same with the tutorial hand on Research
tech_tree              # Tech Research tree, Growth tab, top of the tree, no research running
tech_tree_scrolled     # same after scrolling down (locked nodes visible, to confirm the grey look)
tech_tree_in_progress  # tree with the bottom bar: name, countdown, Help, red "-"
tech_node_popup        # node popup, cost met (Finish with gems, teal Research)
tech_node_popup_short  # node popup with a red (short) cost, if reachable
tech_node_popup_locked # popup of a locked node
```
Also useful: the Academy bubble when a research finished, and the bar after Help was tapped.
