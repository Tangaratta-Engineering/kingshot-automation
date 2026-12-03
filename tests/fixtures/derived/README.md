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
