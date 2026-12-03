# Kingshot automation: plan v0 (for architecture review)

Status: DRAFT. No development until this plan is approved by the user.
Supersedes the priorities in HANDOVER.md (that file assumed a Linux/redroid server and shield-first; see "Changes since handover").

## Goal (user's words, condensed)

Keep the builders busy. Early in the game upgrades last ~1 hour and there are 2 construction queues, so the user has to open the game every 15-30 minutes to queue the next upgrade. Automate that first.

Second item: make sure the game's **Auto Rally** setting is on (check, and turn on if off).

Not wanted now: shields. The server is in peace (no war), so shields are low interest. Keep shield code out of the first pass, but keep the architecture able to add it later (HANDOVER.md has the rules).

## Environment (facts established this session)

- Windows 11 PC, BlueStacks (`C:\Program Files\BlueStacks_nxt\HD-Adb.exe`), ADB serial `127.0.0.1:5575` (NOT 5555), screen 720x1280.
- Game package `com.run.tower.defense`, installed.
- Python venv at `.venv`, with RapidOCR (`rapidocr_onnxruntime`) already working.
- `kingshot.py` exists: read-only helper (`status`, `shot`). It never taps. Reuse its ADB wrapper and OCR.
- Fiddler capture showed the game uses raw TCP sockets (ports 30101, 13321), invisible to HTTP proxies. **Network interception is out. The bot is screen-driven (screenshot, detect, tap). We do not modify or replay packets.**
- BlueStacks currently has a global proxy set to 127.0.0.1:8888 for the Fiddler experiment. Remove it (`settings put global http_proxy :0`) before running the bot.
- `CustomRules.js` in Fiddler logs sessions to `captures/`. Irrelevant to the bot; ignore the folder.
- The user's game account is real. Century Games' terms prohibit automation. Risk is accepted by the user, but the bot should behave humanly: jittered timing, no 24/7 hammering, and no gem spending.

## First-pass scope (MVP)

### Task A: Construction queue keeper

User's description of the UI and flow:

1. A panel slides in from the side of the screen with the growth tasks. It contains the **construction queue** (2 queues early on).
2. Each queue entry has an **arrow** next to the item. Tapping it selects the game's *recommended* building (the game appears to pick the lowest-level building; the user is happy with that, they want to upgrade everything anyway).
3. Then tap **Upgrade**. Repeat: click, upgrade, click, upgrade.
4. Failure case: "not enough resources". Must be handled (see Task B).

Desired behaviour: every N minutes (config, default ~10-15), open the panel, detect idle queue slots (and queue timers via OCR), fill each idle slot via arrow then Upgrade, handle the not-enough-resources dialog, close the panel, return to the home screen.

Open questions about the UI (need screenshots or user answers): how to open the panel, what an idle slot vs a busy slot looks like, whether finished builds need collecting, what the Upgrade confirmation looks like, and what happens when the recommended building is blocked by a prerequisite.

### Task B: Backpack resource handling

The game has resources collected in the city and also **items in the backpack** (cards/tokens from rewards) that must be opened or used to turn into resources. When Task A hits "not enough resources", the bot should open the backpack, use the appropriate resource items, then retry the upgrade.

Rules (proposed, for review):
- Only ever use items that give the specific missing resource (wood/food/stone/iron etc.) and only free items. Never anything that costs gems or real money.
- Cap items used per run and per day (config) so an OCR error cannot burn the whole backpack.
- If it still cannot afford the upgrade after using backpack items, skip that queue and log it, then retry next cycle.
- Speedups and anything else that is not a plain resource item are NEVER used by the bot.

Open questions: what the backpack screen looks like, whether resource items are tapped one at a time or in bulk, quantity pickers, and whether "use" prompts a confirmation.

### Task C: Auto Rally check

Open the rally/auto-join settings, verify Auto Rally is on, turn it on if off. Run once at start and then every few hours (config). Open question: where the setting lives and how on/off is shown.

## Architecture proposal (for the orchestrator to critique)

- Python 3, single process, runs on the Windows PC against BlueStacks over ADB. Linux server is deferred.
- Modules:
  - `device.py`: ADB wrapper (screencap, tap with jitter, swipe, back, app start/foreground check). Extracted from `kingshot.py`.
  - `vision.py`: template matching (OpenCV) and OCR (RapidOCR) helpers, region-based; returns confidence.
  - `screens.py`: screen identification (home/city, side panel, backpack, popup, disconnected, unknown) from templates + OCR anchors. Includes `ensure_home()` recovery (back button, close-popup patterns, relaunch the app as the last resort).
  - `tasks/`: one file per task, uniform interface `due(state) -> bool` and `run(ctx) -> Result`. Tasks: `construction.py`, `backpack.py`, `auto_rally.py`.
  - `scheduler.py`: loop; picks due tasks by priority; jittered intervals; quiet hours; stop-file kill switch.
  - `config.yml`: task enable flags, intervals, caps, quiet hours, ADB serial, dry-run flag.
  - `state.json`: last-run times, per-day counters (backpack items used), last error.
  - `templates/` and `regions.yml`: button images and screen regions, kept as data so game updates do not need code changes.
  - `logs/` plus failure screenshots.
- Safety layer, built before any task acts:
  - **Dry-run mode** (default ON): logs "would tap X at (x,y)" and saves annotated screenshots. No taps.
  - **Gem guard**: any detected gem-cost button or prompt aborts the action. Never tap a button when OCR shows a gem price near it.
  - **Action budget**: max taps per run, and max runs per hour.
  - **Unknown screen** = stop, screenshot, back out; never tap blindly.
  - **Kill switch**: `STOP` file, checked between every action.
  - Verification after each action: re-screenshot and confirm the expected state change.
- Testing: unit tests on saved screenshots (golden images under `tests/fixtures/`) for screen detection and OCR parsing, so most logic is testable without the emulator. Live runs are dry-run first.

## Phases

1. **Foundation**: device, vision, screens, config, dry-run, logging. Capture fixture screenshots with `kingshot.py shot`. Exit: correctly identifies home and the side panel from fixtures.
2. **Task A in dry-run**, watched live. Exit: correctly identifies idle slots and logs the intended taps for a full day.
3. **Task A live**, with gem guard on.
4. **Task B** (backpack), dry-run then live.
5. **Task C** (auto rally).
6. Later: collecting (mail, missions, VIP, alliance help), shield (HANDOVER.md rules), rallies, and the Linux server.

## Changes since handover

- Shield deprioritised (peace time). Construction is now the headline.
- Runs on the Windows PC with BlueStacks first, not redroid on Linux.
- Network traffic inspection was tried and rejected (raw TCP sockets).
- No packet modification, ever.

## What we want from the orchestrator (review round only, NO coding)

1. Critique the architecture and the module split. What is over-engineered for an MVP, and what is missing?
2. Identify risks: brittle screen detection, timing and animation waits, stuck states, ADB flakiness, BlueStacks specifics, DPI and resolution assumptions, ban risk.
3. Suggest how to split the work into independent units for software-dev agents, in a sensible order, with acceptance checks for each.
4. Tell us what information, screenshots or decisions you need from the user before development can start. Be specific.
5. Propose a verification strategy that does not require tapping the live game.
6. Return a revised plan, or a list of changes to this one. Do not write code or modify files in this round.

---

# Revision 1 (supersedes anything above that conflicts). Orchestrator review accepted; user decisions recorded.

## User decisions

- **Queue count:** the second queue is VIP-based (bought for 24 h). The bot must NOT assume 2 queues: read how many queue slots exist and handle that many. More can be added later. The bot never buys or renews VIP/queues.
- **Resources:** there is no buying. Sources are only what is in the city and what is in the backpack. If resources are still insufficient after using backpack items, abort that upgrade (log it, skip the slot). Never any gem purchase.
- **Scheduling is event-driven, not polling:** record each build's **end time** (from the timer on the Upgrade button at start, and from the queue panel timers on later reads). Sleep until the earliest end time (+ small jitter), then act. Fall back to a slow re-check (config, default ~30 min) only when no end time is known or a read failed. Persist end times in `state.json`.
- **Quiet hours:** parked. Not in MVP.
- **Phone/other-device play:** the bot must detect "logged in elsewhere"/disconnect and back off for a long time (config), alerting only via the log for now.
- **`step.ps1`:** deleted (stale, tapped by coordinates, wrong port).

## Accepted orchestrator changes

Allowlist tap gate (only tap a button just recognised in the current frame, text in allowlist, no gem icon/price in or beside it; no coordinate-only taps); single tap gate in `device.py` (dry-run, STOP file, budget, allowlist, logging, annotated screenshot); startup preflight (720x1280, ADB responds, proxy cleared, game foreground); plain loop (no priority scheduler); backpack as a subroutine of construction; regions as constants in one module for now; wait-for-screen-settle instead of fixed sleeps; skip a slot after 2 failed attempts in a cycle; unknown screen = back/home, stop after 3 tries; FakeDevice screenshot replay + safety tests (gem fixtures must yield zero taps); observe-only live dry-run, then one live `--once` cycle while watched; pinned requirements.txt.

## Concrete UI facts from the first screenshots (user_screenshots/)

1. **Upgrade screen** (e.g. Infirmary): title, "Upgrade Bonus", "Requirements" list with green ticks per item (building prereq, food, wood, stone, iron; each row "have/need"), and two buttons: **"Finish" with a gem price (orange) = FORBIDDEN, never tap**, and **"Upgrade" with a clock + duration (teal) = the allowed button**. The duration on the Upgrade button (e.g. 00:56:30) gives the build time, so end time = now + that duration. A requirement row without a tick/with red numbers indicates a shortfall.
2. **"Get More" dialog** (resource shortfall, e.g. Iron 99,093/110,000): lists backpack items for that resource, each with a green **"Use"** button and a count; "(Secured)" variants exist. At the bottom a teal **"Replenish All"** button (user-marked as the one to press) which applies backpack items to cover the shortfall. Allowlist: "Replenish All" (preferred) and per-item "Use". Not allowlisted: anything with a gem icon, anything labelled Buy. After Replenish All, verify the resource bar now meets the requirement, close the dialog, then retry Upgrade once.
3. Note: the screenshots are ~687x1226, not 720x1280, so they were cropped/scaled by the user. Real fixtures must be captured with `kingshot.py shot` at native resolution. Templates will be cut from native captures.

## Still needed from the user before development (screenshots via `python kingshot.py shot <name>`, native res)

1. Home screen, nothing open.
2. Side panel closed and open (and how it is opened: tap or swipe, from which edge).
3. Panel with queue slots: one idle one busy, both busy, both idle; with the arrow visible; and a locked/unavailable slot if one exists (e.g. VIP expired).
4. What happens when tapping the arrow for a building that is blocked by a prerequisite (if reachable).
5. A completed build (any collect/free-help button?).
6. Auto Rally setting, on and off states, plus the path of taps to reach it.
7. Frequent popups (events, offers, daily login).

## Status

Plan is revised and awaiting the user's approval. No development has started. On approval: dispatch units U1 (device + safety), U2 (vision + screens), U3 (runner) in parallel, then U4 construction, U5 shortfall (Replenish All), U6 auto rally, as in the orchestrator's breakdown.

---

# Revision 2: facts from the user's native 720x1280 captures (screenshots/20261203-19*.png)

## Side panel ("growth tasks")
- Closed: a small tab on the left edge, around (15, 548), with a white right-pointing arrow (red dot when something needs attention). Opened by tapping it. When open, the tab is at about (463, 550) with a left-pointing arrow (tap to close).
- Panel has tabs Town / Wilderness / Daily (Town is the default). Town contains four groups: **Building Queue**, **Troops Training**, **Tech Research** (and the rest is out of scope).
- Building Queue rows (y ~ 378 and ~ 450 in the capture):
  - Busy: "<Building> Upgrading" with a green progress bar and a **time remaining overlaid on the bar** (e.g. `02:29:13`). End time = now + that value.
  - Idle, VIP queue 2: "Building Queue 2" with orange text **`Idle(00:53:37 Remaining)`**. The bracketed time is the remaining VIP-granted queue time, not a build timer. It can be used to learn when queue 2 will lock. Idle queue shows a red-dot badge on its arrow.
  - Each row has a teal hexagonal arrow button on the right (x ~ 405). Tapping it is the "go to recommended building" action. Result screen is the Upgrade screen (see Revision 1).
- Troops Training (Infantry/Cavalry/Archer) and Tech Research rows have the same layout, so the same reader can be reused later for training/research. NOT in MVP, but keep the row parser generic.
- Top-bar shows the gem balance (e.g. 2,726) beside a shop cart/gem icon. Gem icons appear in many places, including harmless HUD; the gem guard must only judge icons on or immediately beside the candidate button, not the whole screen.
- The home HUD is animated (timers, red dots, chat ticker, floating events), so screen detection must anchor on stable elements (bottom nav: Conquest / Heroes / Backpack / Shop / Alliance / World; the left-edge tab) and not on whole-screen similarity.

## Auto-Join (the "auto rally" setting)
- Path: bottom nav **Alliance** -> **War** (first tile of the grid) -> Rally tab -> big teal **Auto-Join** button at the bottom -> **Auto-Join dialog**.
- Dialog contains: "Auto-Join time remaining: Locked", "Current Position: Locked", Choose Troops (All In checked), Queue Limit (2), Select type (Terror, Desert Trial ticked), "Only Auto-Join After Exiting Game" (unticked), and two buttons: grey **Stop** and teal **Enable**. Footer: "Auto-Join is available 1 minute after rally call".
- "Locked" for the time remaining / position is how the dialog looks while Auto-Join is NOT running. We have not yet seen the running state. UNKNOWN: whether Auto-Join runs for a limited time and needs re-enabling, whether Enable costs anything, and what the running dialog shows.
- The Enable tap must be allowlisted only after the user confirms that Enable costs nothing (no gems, no items).
- Alliance tab and War tile both carry notification red dots, so those are not reliable "on/off" indicators.

## Impact on the plan
- Construction MVP is well-specified now: panel -> read Building Queue rows -> tap arrow of an idle row -> Upgrade screen -> tap Upgrade (not Finish) -> if requirement short, Get More -> Replenish All -> retry once.
- The current account state (queue 1 busy, queue 2 idle with ~53 min of VIP left) is a good live test for "one idle slot" in observe-only mode.
- Auto-Join task is blocked on the running-state capture and the cost question (below).

## Open questions
1. Auto-Join: what does it look like after tapping Enable (please capture the dialog afterwards)? Does it expire (a countdown instead of "Locked") and need re-enabling? Does Enable cost anything?
2. Is Auto-Join worth doing in peace time (nothing to join), or should rally be deferred until a war/terror event? (The plan can build it and just keep it ready.)
3. user_screenshots/ currently holds only the 2 earlier files; the item-5 captures there did not arrive. Re-save if wanted (optional: the Get More dialog and the Upgrade screen are enough for now).

---

# Revision 3: Auto-Join running state (screenshots/20261203-192424-...post_enable.png)

- After Enable, the dialog shows **"Auto-Join time remaining: 07:59:48"** (an ~8 hour countdown) and **"Current Position: No. 19"** (queue position). Before Enable both read "Locked".
- Buttons change: grey **Stop** becomes orange **Stop**, and teal **Enable** becomes teal **Restart**. The option controls (+/-, slider) go grey while running.
- So Auto-Join expires: it must be **re-armed before the countdown ends**. Detection = OCR the "time remaining" line: `Locked` = off; `HH:MM:SS` = on with that long left. Task rule: if Locked, or remaining < threshold (config, default 1 h), tap **Restart**/**Enable** (whichever is showing), then verify the countdown is back near 8 h. Never tap **Stop**.
- Event-driven timing, same as construction: record the expiry time, sleep until threshold, no polling.
- Allowlist for this task: `Enable`, `Restart`. Denylist: `Stop`. Dialog is reached via Alliance -> War -> Auto-Join; close with the X at the top right of the dialog.
- OPEN: whether Enable/Restart costs anything. The user enabled it once; need confirmation it was free (no gem or item deduction). Also whether Restart resets to a full 8 h or adds time.

## Revision 3 answers (user)
- Enable costs nothing (confirmed). Allowlist `Enable` and `Restart` is approved for the Auto-Join task.
- **Restart = stop and start again**, so it resets the countdown to a full ~8 h (it does not add time). Re-arm rule stands: when Locked, or remaining < threshold, tap Enable/Restart, then verify the countdown is back near 8 h.
- Status: plan awaiting the user's final go-ahead to move to development.

---

# Revision 4: first live cycle findings

- Tapping a Building Queue arrow does not open the Upgrade screen directly: the camera scrolls to the building and a **building info sheet** appears at the bottom (title `<Building> Lv. N`, teal **Upgrade** button at the header's right, other buttons such as `Equipped`). New screen `BUILDING_INFO`; construction taps that sheet's Upgrade through the TapGate, then continues with the Upgrade requirements screen (or Get More if that is what follows). Unknown screens still mean stop/back. The sheet is closed with Android BACK.
- War screen with Auto-Join running: the bottom button reads **Auto-joining...** with the countdown (e.g. `07:22:22`) above it. The task reads the time there and only opens the dialog when re-arming is needed (remaining < threshold, or the button reads Auto-Join). Stop is never tapped.
- Runner: non-live runs no longer persist task last_run/last_result (kept in memory for the loop).

---

# Revision 5: persistent troop training (user spec, 2026-12-03)

Goal: keep troop training queues busy, like construction. Uses the same growth panel: its **Troops Training** group has Infantry / Cavalry / Archer rows, each either `Idle` (red-dot badge on its arrow) or busy (progress bar with remaining time), and in the past `Completed` (green tick on the arrow; collect behaviour UNKNOWN).

User's steps (screens in user_screenshots/training_*.png, cropped/scaled, layout only):
1. Panel (training_1): tap the arrow of an **Idle** troop row (Infantry, Cavalry or Archer).
2. The camera moves to the building (e.g. Barracks) and a floating hex menu appears beside it: **Details / Upgrade / Train** (training_2). A tutorial hand overlay may sit on Train. Tap **Train** only. NEVER Upgrade here (that is the construction task's business) and not Details.
3. Training screen (training_3, e.g. 'Veteran Infantry'): troop tier selector, resource costs (food/wood/stone/iron as have/need), a quantity slider (default left at its current/max value: **select the default, do not change it**), an orange **Finish** button with a gem price (FORBIDDEN, never tap), and a teal **Train** button with a clock + duration (e.g. 01:27:37) = the allowed button. Bottom tabs Barracks / Stable / Range switch buildings: do not touch.
4. After tapping Train (training_4): the screen shows a **Training** bar with the countdown (e.g. 01:27:33) and 'Training 220 Veteran Infantry', an orange Finish (gem price, FORBIDDEN) and a teal **Speedups** button (NEVER tap, it spends items). The countdown is the end time to record, as for construction. Then back out (Android BACK / back arrow top left) to home.

Rules:
- Resources only: if the requirements/costs are not met (red numbers) or Train is unavailable, quit that row and log it. No Replenish, no buying, no gems, no speedups.
- Event-driven: record each troop type's end time in state.json; wake at the earliest; slow fallback re-check.
- `Train` joins the tap allowlist ONLY for the button recognised on the training screen (teal, clock + duration, no gem icon) and for the floating menu's Train hex (label 'Train', no gem). `Speedups`, `Finish`, `Upgrade`(on the floating menu), `Details` stay refused in this task.
- Same safety layer: single TapGate, dry-run default, allowlist, STOP file, budget, FakeDevice tests, observe-only.
- Handle `Completed` rows safely (if a tap on the green-tick arrow collects troops, that is okay only once confirmed by the user; until then skip those rows and log).
- Open items to confirm with the user: what the arrow does on a `Completed` row; whether the tutorial hand ever blocks the Train hex; any troop-count cap or the quantity slider default behaving oddly; how often training should refill (e.g. keep all three types busy always?).


# Revision 5 answers (user)

1. A Completed row (green tick) only shows the last batch finished; treat it like Idle (arrow -> building -> train again; no collect step).
2. The tutorial hand overlay does not block the Train button; a tap goes through it.
3. Keep all three troop types (Infantry, Cavalry, Archer) busy at all times.

# Revision 5 design

The `troop_training` task (`ksbot/tasks/troop_training.py`, registered between construction and auto_join, `tasks.troop_training.enabled` defaults to false) reads the growth panel's Troops Training rows with `screens.parse_troop_rows`, records busy rows' end times in `state.training_end`, and for each enabled type (infantry, cavalry, archer, in that order) whose row is Idle or Completed (treated identically) taps its arrow, then the floating menu's Train hex, then the Train button on the training screen, and records the countdown shown on the in-progress screen. Each attempt starts from a freshly read panel because targets are frame-bound. It aborts the type, tapping nothing but navigation, on any parse failure, troop mismatch, resource shortfall, unreadable costs, zero quantity, missing Train button or unexpected screen; a shortfall means skip (no Replenish, no buying). Every button tap goes through one helper that allows only the button named Train (plus nav targets), so Upgrade, Details, Finish, Speedups, Use and Replenish All are refused even if a parser returned them. Unfilled types are kept in `state.training_idle` and retried on `scheduling.fallback_recheck_minutes`. The runner's observe-only mode also records troop end times from the open panel. A full 3-type cycle costs about 5-6 taps per type against the shared `safety.max_taps_per_cycle`.
