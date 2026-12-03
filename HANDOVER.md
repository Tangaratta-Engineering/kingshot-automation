# Kingshot automation: handover

Written 2026-11-30, from a session on a Windows 11 PC. You (the new session) are running on the Linux server that is meant to host this. Nothing has been built, installed or run yet.

## Goal

I've started playing the mobile game Kingshot and don't want to spend money on it. Automate routine play:

1. Keep my city shield up (highest priority)
2. Join (or start) rallies
3. Collect rewards: mail, missions, VIP, alliance help, event bonuses
4. Nice to have: troop training, upgrades, gathering

The Windows PC is not always on, so this should run headless on the Linux server.

## Decisions so far

- Use KingshotAuto as the **basis**: reuse its button images, screen positions and task flows in a small new program. Don't run it as is.
- **A dropped shield is far worse than wasted gems.** If in doubt, shield. Gems may be spent as a last resort. (This replaces an earlier suggestion that the bot should never spend gems.)
- Nothing else should ever spend gems. No real-money purchases, ever.

## Open questions (ask me)

- How many gems may emergency shields use per day or week?
- Is a Discord webhook OK for phone alerts?
- Is the server at home or rented?
- Does the game show a rally **Auto-Join** button, and how is it unlocked?

## First step on the server

Check what we're working with:

```sh
uname -a; lscpu | head -25; free -h; df -h /; docker --version; ls -l /dev/kvm
```

## Proposed design

- **Android:** redroid (https://github.com/remote-android/redroid-doc), Android in Docker with no display. Fallback: the official Android emulator, headless.
- **Bot:** Python, ADB for screenshots and taps, OpenCV template matching, Tesseract for timers.
- **Alerts:** Discord webhook, plus a "still alive" monitor hosted off this server.
- **Remote view:** scrcpy over LAN or VPN, for logging in and fixing things. Never expose the ADB port to the internet (redroid publishes it on all interfaces if mapped carelessly; bind to localhost).

## Shield rules

1. Timer readable with plenty left: do nothing.
2. Timer low or definitely missing: apply a shield.
3. Timer unreadable: retry for a few seconds, then apply anyway, unless our own record shows a recent shield with ample time left, in which case alert.
4. Order: free rechargeable shield, then owned shields, then buy with gems.
5. Verify it worked. If not confirmed, retry and send an urgent alert.
6. Cap gem purchases (for example one per shield period) so a reading fault can't drain gems.
7. Renew a few hours early, not 30 minutes.
8. A shield can end early (for example if I attack someone). Alert on that.
9. Read timers longer than 24 hours (format not yet seen).

No promise that it can never drop: for long absences or high-risk events I apply a long shield by hand.

## Phases

| Phase | Work | Move on when |
|---|---|---|
| 0. Feasibility | Android on the server, install Kingshot, log in | Stable for 48 hours on a throwaway account |
| 1. Shield | Shield rules, gem limit, alerts, "still alive" check | A week of correct renewals, including forced failures |
| 2. Collecting | Mail, missions, VIP, alliance help | Runs unattended without getting stuck |
| 3. Rallies | In-game Auto-Join if available, else tap to join | Joins reliably, leaves marches as I want |
| 4. Extras | Gathering, healing, training | Optional |

**Phase 0 can sink the idea.** Unverified: whether Kingshot runs in containerised Android, whether it needs ARM translation on x86, whether it refuses emulators, and how to install it there (redroid has no Play Store by default; get the game from a trustworthy source, not a random APK site).

Also expect: opening the game on my phone may disconnect the bot (back off, but alert if the shield is due); a data-centre IP may look more unusual than a home one.

## KingshotAuto notes

Repo: https://github.com/KingshotAuto/Kingshot-bot (MIT, keep the licence notice with anything reused). Reviewed at commit `3cc4c43`.

```sh
GIT_LFS_SKIP_SMUDGE=1 git clone https://github.com/KingshotAuto/Kingshot-bot.git
```

(A Git LFS object is missing upstream, so a normal clone fails if git-lfs is installed. See its issue #1.)

The review was **targeted** (network calls, process launches, build scripts, shield and rally logic), not every line. No networking code or credential theft was seen. Nothing was built or tested.

- Windows only: WPF interface, drives LDPlayer, and 41 of 96 Bot.Core C# files reference Windows-specific APIs.
- Don't use its release zip: both CI runs failed and the zip was uploaded separately, so it can't be matched to the source.
- Do not run its binaries.

Useful parts:

- `templates/images/<task>/` has the button images (`autoshield`, `Auto Rally`, `claimmail`, `claimmissions`, `collectvip`, `alliance`, `recovery`, `startup`). They may be out of date.
- Screen coordinates appear to assume 720x1280 portrait (inferred, not confirmed).
- Android package name used by `StartupTask.cs`: `com.run.tower.defense`.
- `Bot.Core/Tasks/Modules/AutoShieldTask.cs`: navigation is city-bonus icon, then shield icon. Timer region (x, y, w, h) = 325,275,138,29. Rechargeable count = 554,410,65,32. Use buttons for 2h/8h/24h/72h sit near x=548 at y=535/685/837/986.
- Its shield bugs, not to be copied: an unreadable timer is treated as "no shield"; it only parses `HH:MM:SS`; it has a "buy and use" fallback with no spending limit; no backup shield is configured by default.
- `FarmingTask.cs` can buy a gather boost with gems. Don't port that.
- `AutoRallyTask.cs` turns on the game's own Auto-Join if present and also joins by tapping. Whether it starts rallies was not verified, though the README says it does.
- It runs as administrator, kills other processes during port recovery and can delete ADB keys. Don't port those.

## Screenshots needed from me (720x1280)

- Shield screen with a shield running (ideally one over 24 hours)
- Shield screen with no shield
- The use/confirm prompts, including the buy-with-gems one (**don't confirm a purchase just to capture it**)

## Risks and background

- Century Games' terms (https://www.centurygames.com/terms-of-service/) prohibit "auto" and "macro" software and allow suspension or deletion on suspicion. They also ban sharing login details. I found no confirmed ban reports, which doesn't make it safe.
- Rejected: `kingshot-bot/kingshot-bot` on GitHub. README only, advertising a closed installer from kingshot-bot.com that asks for Google/Facebook sign-in; a May 2026 ANY.RUN run said "Malicious activity" (flags mostly appear to come from the bundled .NET installer, so not proof). Don't download it.
- Other bots seen (BoostBot, QuorBots, Phantom) are closed source and Windows based as far as I saw, and were not audited. BoostBot also sells a hosted "Bot Server", which was not looked into for safety.
- In-game Auto-Join and free shield rules could not be confirmed from any source. Check in the game.
- Gift codes: redeem on the official redemption page.
