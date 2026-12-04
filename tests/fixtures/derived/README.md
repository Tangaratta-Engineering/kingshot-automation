# Derived fixtures (NOT native)

These PNGs are DERIVED from the user's cropped/scaled images in `user_screenshots/*.webp` by
`tools/make_derived_fixtures.py` (resize to width 720, top-aligned, padded with dark grey or
cropped to 1280 px high). Geometry is approximate (a few percent off a native capture) and
the building-menu one has no home bottom-nav labels.

They are used for parser and sequence tests only (`tests/test_training_screens.py`,
`tests/test_navigation.py`). Never tune region constants to them: replace them with native
captures (see the missing-fixture list in `../README.md`) and re-check the regions.

| File | Source | Shows |
|---|---|---|
| `building_menu_train.png` | `training_2_barracks_menu_train.webp` | Floating Details / Upgrade / Train hex menu beside the Barracks, tutorial hand on the Train hex (label visible) |
| `training_screen_hand.png` | `training_3_train_screen.webp` | Training screen (Veteran Infantry); the hand covers the "Train" label and part of `01:27:37` |
| `training_in_progress.png` | `training_4_training_started.webp` | Same screen after tapping Train: `Training 01:27:33`, `Training 220 Veteran Infantry`, orange Finish, teal Speedups |

## Get More (layout-only)

`get_more_replenish.png` is `user_screenshots/replenish resources.png` (a ~657x1057 crop of the construction "Get More" dialog, Iron 99,093/110,000, five `Use` rows, teal Replenish All) run through `to_frame` of `tools/make_derived_fixtures.py` (resize to width 720, top-aligned, padded). NOT native, no close X in it; used by `tests/test_tech_native.py` as the dialog the research flow meets after Research on a short cost (the real one has not been seen yet).

## Tech Research (layout-only)

Built by `tools/make_tech_fixtures.py` from `user_screenshots/Tech_Research*.png`, which are NOT native: `Tech_Research.png` is a BlueStacks window capture (title bar, toolbar, side strip) cropped to the game area, the others are ~690x1226 game crops; all are resized to 720x1280, so geometry is a few percent off a native capture. Used only by `tests/test_tech_screens.py`; never tune regions to them alone.

| File | Source | Shows |
|---|---|---|
| `tech_panel_idle.png` | `Tech_Research.png` | Growth panel, Tech Research row `Idle` with the arrow (carries the user's red annotation box) |
| `tech_academy_menu.png` | `Tech_Research_2.png` | Academy floating menu Details / Upgrade / Research, tutorial hand over the Research hex (label visible) |
| `tech_tree.png` | `Tech_Research_3.png` | Growth tree: tabs, MAX / 2/3 / 1/3 / 0/3 nodes, cyan lines, greyed nodes cut off at the bottom edge |
| `tech_node_popup.png` | `Tech_Research_4.png` | Node popup `Tool Enhancement III`: five costs met, orange Finish 326 gems (forbidden), teal Research `00:24:23`, X |
| `tech_tree_in_progress.png` | `Tech_Research_5.png` | Tree scrolled ~60 px with the in-progress bar: name, `00:24:20`, teal Help, red "-" cancel (never tapped) |
