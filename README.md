# Kingshot bot

Screen-driven helper for Kingshot running in BlueStacks (720x1280). It does two things:

- **Construction**: keeps the building queues busy. It reads queue end times, sleeps until the earliest one, then queues the next upgrade (using backpack "Replenish All" on a resource shortfall).
- **Troop training** (off by default, `tasks.troop_training.enabled`): keeps the Infantry, Cavalry and Archer training queues busy.
- **Tech Research** (`tasks.tech_research.enabled`, on by default but NOT verified live: the first live run is still pending): keeps the Academy's research trees researching, using backpack "Replenish All" on a short cost.
- **Auto-Join**: re-arms the alliance Auto-Join before its ~8 hour countdown runs out.

It is event-driven (no fixed polling): it records end times in `state.json` and wakes at the earliest one plus a small random jitter, with a slow fallback re-check.

## Safety model

- **Dry-run is the default.** Nothing is tapped; the bot logs "would tap" and saves annotated screenshots to `logs/shots/`. Real taps need `--live` on the command line (there is no live setting in `config.yml`).
- **Dry-run records are not persisted.** A non-live run keeps task last-run/result in memory only (so the loop does not repeat at once) and never writes them to `state.json`, so it cannot postpone a later live run. Observed times (queue end, Auto-Join expiry) are still saved.
- **Allowlist gate.** Every tap goes through one gate: only a button just recognised in the current frame, whose label is on the allowlist, with no gem icon or price on or beside it. No coordinate-only taps. Per-cycle and per-hour tap budgets apply.
- **Never gems.** Anything with a gem price (e.g. "Finish") is refused. The bot never buys, renews VIP or presses Stop.
- **City first.** Every cycle, before a due task runs (and again between tasks), the bot returns to the city, tapping the world map's Town button if needed. It does nothing when no task is due, and never in `--observe-only`.
- **STOP file.** Create a file named `STOP` in the project folder; the bot exits at the next check (within seconds, even while sleeping).
- **Preflight.** Refuses to start if the screen is not 720x1280 or a BlueStacks HTTP proxy is set. It never starts the game; if the game is not in the foreground it waits.
- **Disconnect / reconnect.** The "account logged in on another device" screen never goes away by itself, so the bot reconnects politely (it kicks your phone session, so it never does it at once). First sight: screenshot to `logs/shots/*-DISCONNECTED-first-seen.png`, an `ALERT:` log line, `disconnect_first_seen` in state, no tap; re-check after `reconnect.wait_minutes` (5). Still there: tap **Reconnect** (TapGate only; the teal button found by colour plus the OCR label, never **Contact Us**), then wait up to `reconnect.load_wait_seconds` (90) for the city using the normal recovery (Back presses bounded, never a tap on an unknown screen). If the screen is seen again within `kick_window_minutes` (5) of a reconnect you were kicked straight back (you are playing): `ALERT:`, no tap, back off by the ladder `backoff_minutes` [15, 30, 60] (last value repeats), then tap Reconnect directly; `stable_minutes` (30) connected without a kick resets the ladder. At most `max_reconnects_per_day` (12, local midnight) taps; a file named `NO_RECONNECT` (path: `reconnect.no_reconnect_file`) means never tap Reconnect, only screenshot, log and wait. STOP still stops everything; dry-run logs "would tap Reconnect"; observe-only never taps. `scheduling.disconnected_backoff_minutes` now only applies when the Reconnect button cannot be found. All keys live under `reconnect:` in `config.yml`.
- **Tutorial hand.** The animated tutorial hand can cover button labels. On the building info sheet and the requirements screen only, when the hand is detected (gold cuff + glove greys + outline) and a blank spot of the tan header strip verifies (no text, no button colour, no edges), the construction task taps it once (nav target `dismiss_hand`, construction only) to make the hand vanish, then re-reads: same popup -> normal path (colour fallback if the hand stayed); anything else -> backs out and aborts the slot. The training screen and the floating hex menu have no verified blank spot, so nothing is tapped there. A popup's map backdrop is never tapped (that closes the window).
- **Floating hex menu in construction.** After a Building Queue arrow the game sometimes shows a hex menu (Details / Upgrade / Heal or Train) instead of the info sheet. The construction task taps its **Upgrade** hex once (nav target `menu_upgrade_hex`, construction only; troop training refuses it), then continues as usual; an unknown screen is backed out of with Android BACK (max 3), never a tap.
- **Finished-training bubble.** After a queue-arrow tap (construction) or a Completed-row tick tap (troop training) the game moves the camera to a building; if its troop training finished, a bubble floats above it and no menu opens. If the screen is then plain city view, the task taps the building at the camera centre once (nav target `building_at_camera`, box 120x110 at (280,510); once per slot / per troop type per cycle) and re-reads: a menu or sheet continues the normal flow (troop training only ever taps Train there), otherwise the panel is re-read (construction retries the arrow once). The gem guard is skipped for this one target (blue roofs trip it; the parser requires plain city view and no text in the box). `tasks.troop_training.enabled` now defaults to true.

## Setup

```
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Edit `config.yml` if your ADB path or serial differs (defaults: BlueStacks `HD-Adb.exe`, `127.0.0.1:5575`).

**Clear the BlueStacks proxy yourself first** (left over from the Fiddler experiment). The bot will refuse to run while one is set and will never change it. The command is:

```
"C:\Program Files\BlueStacks_nxt\HD-Adb.exe" -s 127.0.0.1:5575 shell settings put global http_proxy :0
```

## Running

```
.\.venv\Scripts\python.exe -m ksbot --observe-only --once   # read only: screenshot, parse, record times
.\.venv\Scripts\python.exe -m ksbot --once                  # dry-run: logs what it would tap
.\.venv\Scripts\python.exe -m ksbot --live --once           # one real cycle: watch it
.\.venv\Scripts\python.exe -m ksbot --live                  # continuous, once you trust it
```

Other flags: `--config PATH`, `--verbose` (DEBUG log). `--live` and `--observe-only` cannot be combined. `python -m ksbot --help` lists exit codes (0 ok, 2 usage/config, 3 preflight failed, 4 gave up waiting for another instance, 130 Ctrl+C).

Stop: create a file named `STOP` in this folder (delete it before the next start), or press Ctrl+C.

### Only one bot taps at a time (queue)

Every live or dry-run process takes an OS file lock on `ksbot.lock` (project folder) for the length of each cycle and releases it while it sleeps. So a manual `python -m ksbot --live --once` slips in between the supervised bot's cycles instead of colliding with it. If the lock is held, the process queues: it polls every few seconds and logs `waiting for another bot instance (pid N)` about once a minute. After `scheduling.lock_wait_minutes` (default 20) it gives up with a clear message and exit code 4. Creating `STOP` while queued exits cleanly. The OS frees the lock if a process dies, so there is no stale-lock cleanup; the lock file only records the holder's pid and start time for the message. `--observe-only` is read-only and neither takes nor waits for the lock. `supervisor.py` holds `ksbot.supervisor.lock` for its lifetime: a second supervisor refuses to start (exit code 4) and launches no bot.

## Construction flow

1. Close anything open and go to the home screen (never guessing: unknown screen = at most 3 Back presses, then stop).
2. Open the growth panel (left-edge tab), Town tab, and read the Building Queue rows. Busy rows give an end time (the timer on the progress bar); the idle row's `Idle(.. Remaining)` is recorded as the VIP queue lock time. Locked or unreadable rows are logged and never acted on.
3. For each idle row (at most `max_attempts_per_slot` tries): tap its arrow (the recommended building). The game scrolls to the building and shows a **building info sheet** at the bottom: tap the sheet's header **Upgrade**, which opens the Upgrade requirements screen (or, occasionally, the Get More dialog directly), then tap **Upgrade** there (never Finish). If the screen is not an Upgrade screen, or has no Upgrade button (blocked prerequisite), the slot is skipped.
4. Resource shortfall ("Get More" dialog): tap **Replenish All** once, then **Upgrade** once more. If it is still short, an unknown dialog appears, or the daily cap is reached, the slot is skipped and nothing is bought. Per-item "Use" is never tapped.
5. Re-open the panel to confirm the row is busy (the panel timer wins), close the panel, and sleep until the earliest end time. A queue that stays idle is retried on the slow fallback (`scheduling.fallback_recheck_minutes`), not hammered.

`tasks.construction.max_replenish_per_day` (default 10) caps Replenish All taps per day; `0` disables them. In dry-run the flow stops at the first simulated tap and logs what it would tap next (`dry_run_stopped`), because the screen would not really change.

### House-style sheets (furniture Upgrade)

For some recommended buildings (e.g. `House 4 Lv. 4`) the info sheet has no teal header Upgrade: the header shows a progress bar with a percentage at its right end (grey when empty, green as it fills: `0%` ... `99%`) and the body shows a furniture item (`Bunk Bed`) with a teal **Upgrade** carrying a resource cost (`72.3K/100`) and a `Time 60s` row. The user chose to upgrade that furniture so the house progresses. `screens.parse_furniture_upgrade` offers the nav target `furniture_upgrade` (construction only; troop training and tech research refuse it, and construction's `_tap` allows it only inside this flow) when: the header has the bar (its `NN%` text, or its grey/green shape when OCR misses the text, for any fill) and no teal header button, the body button is teal, its cost reads have >= need with no red digits (the button is OCR'd on its own if the full-frame pass drops the cost line), and no Finish/Stop/Speedup/gem word or gem-blue pixels touch it. A resource cost like `977.3K/100` is not a gem price (the gate's price rule only matches lone numbers); real gem prices stay refused. On the Mill sheet the Workbench body Upgrade is GREY and is never tapped, and sheets with a teal header Upgrade (Mill, Defense Tower) keep the header button as the only target. `screens.house_progress` reads the `%` (logged every time).

Holding the furniture Upgrade repeats the upgrade, so the flow HOLDS it instead of tapping repeatedly. New gate input `TapGate.hold(target, seconds)` (adb `input swipe x y x y <ms>`, `AdbDevice._send_hold`, `FakeDevice.holds`): allowed ONLY for the `furniture_upgrade` target, and only while the CURRENT frame still parses as a House sheet offering that exact button; it runs every tap check (allowlist, deny words, fresh frame, box sanity, gem check, STOP file, budget), refuses any duration above 8 s (`HOLD_MAX_SECONDS`; the flow holds 5 s), logs `would hold` in dry-run and sends nothing, never runs observe-only, and the point is the middle of the button with a few px of jitter. After EVERY hold the sheet stays open, a fresh frame is read (still the same House sheet with the button in the same place? what is the `%` now?) and only then is the next action decided. A hold that did not raise the `%` is followed by one fallback tap. The loop stops when a teal header Upgrade appears (house complete: the normal header-Upgrade flow continues for that slot), when the `%` has not risen for 2 consecutive hold+tap rounds, when the screen changes or is unrecognised (bounded BACK, never another action), at 100% without a header Upgrade, or at the caps: `tasks.construction.max_furniture_holds_per_run` (default 6; holds and fallback taps both count) and `tasks.construction.max_furniture_per_day` (default 100, 0 = never; each hold or tap is one action). When the run ends having raised the `%`, `state.furniture_recheck` schedules the next check 30 s later so the daily total can be reached (6 actions per run alone would take 17 runs); with no progress the normal schedule applies. Unverified live: how the game reacts to a long press, whether the sheet stays open, how quickly the `%` rises.

## Troop training flow

Disabled by default (`tasks.troop_training.enabled: false`). Enable it in `config.yml` only after watching a dry-run (run without `--live`) and a first `--live --once` cycle. `infantry`, `cavalry` and `archer` switch individual types; `max_attempts_per_type` (default 1) is the tries per idle type per cycle.

1. Open the growth panel and read the Troops Training rows (Infantry / Cavalry / Archer). Busy rows give an end time, stored per type in `state.json`.
2. For each enabled type, in that order, whose row is **Idle or Completed** (Completed only shows the last finished batch, so it is treated exactly like Idle, with no collect step): tap its arrow. The camera moves to the building and a floating Details / Upgrade / Train menu appears. The tutorial hand overlay sometimes sits on Train; a tap goes through it.
3. Tap the menu's **Train** hex, then check the training screen: costs read, no shortfall, the right troop, quantity not 0, a Train button present. The quantity slider is left at its default. Then tap **Train** and read the countdown on the in-progress screen as the end time.
4. Each type starts from a freshly read panel (targets are only valid for the frame they were found in); the next read also confirms the previous type is busy (a warning is logged if not).
5. Wake at the earliest end time. Types that stayed idle are retried on `scheduling.fallback_recheck_minutes`.

Never tapped: Upgrade, Details, Finish, Speedups, Use, Replenish All (the task refuses any button but Train, even if a parser returned one). A resource **shortfall means skip**: no Replenish, no buying, no gems; the type is logged and retried later. Anything unexpected after a tap (unknown screen, dialog, wrong troop) aborts that type touching nothing but navigation back home. In dry-run the flow stops at the first simulated tap (`dry_run_stopped`).

Tap budget: a full 3-type cycle costs about 5-6 taps per type (arrow, Train hex, Train, back out, panel open/close), counted against `safety.max_taps_per_cycle` (30), which is shared with construction.

## Tech Research flow

**On by default (`tasks.tech_research.enabled: true`, set false to stop it) but NOT verified live: the first live run is still pending**; the parsers were written from the user's non-native screenshots plus a few native popup/tree captures, see `tests/fixtures/derived/README.md`. Settings: `max_swipes` (default 4, 0-4, PER TAB), `tabs`, `tap_help` (default true) and `max_replenish_per_day` (default 3, 0 = never replenish). Research is ON by default because the user explicitly approved switching it on. Watch the first cycle.

1. Open the growth panel and read the **Tech Research** row. Busy gives an end time (`research_end` in `state.json`, also recorded by `--observe-only`). Idle: tap its arrow. Completed: collect first through the tick hex and, in the plain city view, the building at the camera (once), like troop training.
2. The camera moves to the Academy and shows the floating Details / Upgrade / **Research** menu: tap the Research hex (nav target `menu_research_hex`, this task only).
3. **Trees.** `tasks.tech_research.tabs` (default `[growth, economy, battle]`; "battle" is the third tab, the War tree; any subset or order, unknown names rejected) is tried in order until one research starts. The game opens the tree on the last viewed tab, so the selected tab is read first and the wanted one is tapped only when it is not selected (nav `tech_growth_tab` / `tech_economy_tab` / `tech_battle_tab`, each offered only on a tree screen where that tab is not selected; one tap per tab, a tab that did not change is skipped, never re-tapped). On each tree pick the **first available node, top to bottom, left to right**: skip `MAX`, locked (grey hex), cut-off and blocked (requirement row with a **Go** button, no Research button) nodes. Tap it (nav `tech_node`). "No option" on a tab = no node startable after its bounded swipes; the task then moves to the next tab. If no tab has anything it logs `no research available on any tree` and retries on `scheduling.fallback_recheck_minutes`.
4. On the node popup (costs are food / wood / stone / iron / gold, have/need): if the costs are unreadable or there is no teal Research button, close the popup (its X, else Android BACK) and try the next node; never buy, never gems. If all costs are met, tap the teal **Research** button (the only allowlisted `Research`; found by label or by colour + clock beside the orange Finish).
   **Short cost (any red/short requirement) with the Research button present**: same flow as construction. Tap Research (it spends nothing when short) and expect the **Get More** dialog; tap **Replenish All** once (the same parser, `screens.parse_get_more`, and the same gate allowlist entry as construction; never a per-item `Use`, never anything with a gem icon or price, never buy); close the dialog (its X, else BACK) and re-read the popup. Cost now met: tap Research once more (then step 5). Still short, no Replenish All button, an unknown or unchanged screen: close the popup and go to the next node (an unknown dialog backs out with bounded BACK and nothing else is tapped). At most ONE Replenish All per node attempt. `tasks.tech_research.max_replenish_per_day` (default 3, `0` = never: a short node is skipped without tapping Research or opening Get More, as before) is counted on research's OWN per-day counter `research_replenish` in `state.json`, independent of construction's `replenish` counter and cap (`tasks.construction.max_replenish_per_day`, default 10): neither task can use up the other's budget. **Stop when it does not help**: a Replenish All that does not leave the cost met (still short, unknown screen) sets the per-day flag `research_replenish_failed`; while it is set no further Replenish All is made that day, so a run never replenishes on every short node of every tab (the remaining short nodes are only read and skipped). The flag clears when a Replenish All does make the cost met, and a new day starts clean.
5. Read the countdown on the in-progress bar as the end time, then tap its teal **Help** button once (nav `research_help`) when `tap_help` is true.
6. If nothing is available on screen: a **bounded swipe** (see below), rescan, at most `max_swipes` times, then give up with the log line `no research available`.

Never tapped: the orange **Finish** (gems), the red **"-" cancel** button, Speedups, the teal **Go**, per-item **Use**, Buy, the tree's list icon, other tabs, any button but Research and (inside the shortfall flow only) Replenish All (`tasks/tech_research.py` refuses them even if a parser returned one; troop training and construction refuse the three new nav targets and the Research button, and troop training still refuses Replenish All). The gem guard still applies to every tap: for example the blue-armoured Camp Expansion icon trips it on the derived fixture and is simply skipped as "not tappable", never forced.

**Swipe.** `TapGate.swipe` is the only drag the bot can make. It is refused unless the current frame is identified as the tech tree, uses one fixed region (x ~250, y 1000 -> 450, +-18 px of jitter, 450 ms), counts against the tap budget plus a hard cap of 12 swipes per cycle (3 tabs x `max_swipes` 4, which is why `max_swipes` is limited to 4), honours the STOP file, logs `would swipe` and sends nothing in dry-run, and does not exist in observe-only (no gate). After each swipe the task compares frames (`screens.tree_moved`); if the tree did not move, it stops.

## Auto-Join flow

Auto-Join lapses after about 8 hours, so the `auto_join` task re-arms it. It goes to
Alliance -> War. The War screen's bottom button reads "Auto-Join" (off) or "Auto-joining..."
(running, with the remaining HH:MM:SS above it). While running with at least the threshold left
the time is read from the War screen, the expiry is recorded and no tap is made (an unreadable
time also taps nothing). Otherwise it opens the dialog, reads the "time remaining" line and records the expiry in
`state.json`; the runner wakes it `rearm_threshold_minutes` (default 60) before expiry.
If the dialog says Locked, or the countdown is under the threshold, it taps Enable/Restart
once (the only buttons it may tap; Stop is never tapped), re-reads the dialog and counts the
re-arm only if the countdown is at least `expected_full_hours` minus
`verify_tolerance_minutes` (default 15). An unverified re-arm is not retried in the same
cycle and the task reports `failed`. An unreadable countdown taps nothing but the close X.

### Fixtures still missing

Capture each with the game showing that screen (native 720x1280), then copy `screenshots/<timestamp>-<name>.png` to `tests/fixtures/<name>.png`. The tests for these skip until the files exist.

```
python kingshot.py shot upgrade_screen       # Upgrade screen with the orange Finish button visible
python kingshot.py shot get_more_dialog      # the "Get More" shortfall dialog with Replenish All
python kingshot.py shot queue_both_busy      # panel open, both queues busy
python kingshot.py shot queue_both_idle      # panel open, both queues idle
python kingshot.py shot queue_locked         # panel open, VIP queue locked
python kingshot.py shot prerequisite_blocked # arrow tapped on a building blocked by a prerequisite
python kingshot.py shot disconnected         # the "logged in elsewhere" / disconnected dialog
python kingshot.py shot building_menu_train  # floating Details/Upgrade/Train menu beside a building
python kingshot.py shot training_screen      # training screen with costs, Finish and Train
python kingshot.py shot training_screen_hand # same, with the tutorial hand over Train
python kingshot.py shot training_in_progress # after Train: Training bar, countdown, Speedups
python kingshot.py shot training_shortfall   # training screen with a red (unaffordable) cost
python kingshot.py shot troop_rows_completed # panel with a Completed (green tick) troop row
python kingshot.py shot troop_rows_all_busy  # panel with all three troop rows busy
```

Native captures now exist for the panel row (idle / busy), the blocked and available node popups, the Growth tree (top and scrolled) and the Economy tree with the in-progress bar (`tests/fixtures/tech_*_native.png`, tests in `tests/test_tech_native.py`). A node popup with a requirement row (for example `Academy Lv. 12` with a teal **Go** button) has no Research button, so the node is closed and skipped; Go is never a target. Still missing natively: Academy menu without the hand, a Completed row, a short-cost popup. Tech Research needs NATIVE captures (720x1280), see `tests/fixtures/README.md` for the list (`tech_panel_idle`, `tech_academy_menu`, `tech_tree`, `tech_tree_scrolled`, `tech_node_popup`, `tech_node_popup_short`, `tech_tree_in_progress`, `tech_row_completed`, ...). Until they exist its tests run on derived fixtures and the native ones skip.

## Where things go

- `logs/ksbot.log` (rotating) and the console: what the bot saw and did; look for `next wake at ... because ...`.
- `logs/shots/`: annotated dry-run/live tap screenshots and failure screenshots.
- `state.json`: queue end times, Auto-Join expiry, per-task results, daily counters. A corrupt file is kept as `state.json.bad` and a fresh state is used.

## Tests

```
.\.venv\Scripts\python.exe -m pytest -q
```

Tests use fakes and saved fixtures only; they never touch the emulator.
