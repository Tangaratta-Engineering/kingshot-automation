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
