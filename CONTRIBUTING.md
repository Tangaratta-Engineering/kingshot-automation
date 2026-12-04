# How changes get made (agents and humans)

Every change to the bot goes through a branch and a pull request. Nothing is committed straight to
`main` any more. The bot that plays the real game account runs from the main working directory
(`C:\Users\George\Documents\projects\kingshot`, the "live checkout"), so that directory must only
ever change by a reviewed merge.

## Who does what
- **Author agent** (software-dev): works in a worktree, commits, pushes the branch, opens the PR.
  Never runs the bot, `adb` or `kingshot.py`, never touches the game or the emulator, never edits the
  live checkout.
- **Reviewer** (software-orchestrator): must be a different agent from the author. Reviews and posts
  the verdict. Never merges, never pushes, never edits files, never runs the bot.
- **Coordinating session** (the conversation with the user): the only one that merges, deploys and
  restarts the bot, and the only one that talks to the user about holds.

## 1. Work on a branch, in its own worktree
- One branch per change: `feature/<short-name>`, `fix/<short-name>` or `docs/<short-name>`.
- Never edit files in the live checkout and never switch its branch. Use a separate worktree:
  `git worktree add ..\kingshot-worktrees\<name> -b <branch> main`
  (agents launched with worktree isolation get one automatically).
- Run tests with the shared virtualenv from inside the worktree:
  `C:\Users\George\Documents\projects\kingshot\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider`
  (the full suite is slow and uses every core: run targeted files while working, the full suite once).

## 2. Commit
- Small, clear commits. End every commit message with the attribution lines the session gives you
  (a `Co-Authored-By:` line and a `Claude-Session:` line); do not invent or hard-code them.
- Never commit `captures/`, `logs/`, `screenshots/`, `user_screenshots/`, `state.json`, `.venv/`,
  lock files, the STOP / NO_RECONNECT files, or file-sync conflict copies (`.gitignore` covers them).

## 3. Open a pull request
- Push the branch and open a PR against `main` with the template (`gh pr create --base main`).
- Fill in: what changed and why, how it was tested, **what is not verified on the real game**, and the
  **Safety impact** section.

## 4. Review (required, by a different agent)
The reviewer must:
1. Read the diff (`gh pr diff`) and the files around it.
2. Run the relevant tests (the full suite for anything touching `safety.py`, `device.py`, `screens.py`,
   `runner.py` or a task).
3. Check the safety rules explicitly and say so in the review:
   - no new way to tap Finish, Speedups, Stop, Buy, the red cancel button, gem or price buttons;
   - no coordinate-only taps; every tap still goes through `TapGate`;
   - no loosened allowlist, deny rule, gem check or budget (a gem-check exemption or margin change
     counts as a loosening and must be called out);
   - dry-run still the default (it lives in the code: the bot only taps with the `--live` flag, there is
     no config switch); tasks that have never run on the real game stay off in `config.yml` until the user approves switching them on.
4. Post the verdict as a PR review comment that starts with exactly one of
   `ORCHESTRATOR VERDICT: APPROVED` or `ORCHESTRATOR VERDICT: CHANGES REQUESTED`, followed by the lines
   `Reviewed commit: <full head sha>` and `Safety rules loosened: NONE` (or the list), the tests that were
   run, and any suggestions. Then set the label `orchestrator-approved` (or `needs-changes`).
   GitHub does not let the account that opened a PR approve it, so the comment and the label are the
   approval.
5. **An approval covers the commit that was reviewed.** A label without a verdict comment whose
   `Reviewed commit:` equals the current head is not an approval. Any push after the verdict needs a fresh review
   and label. The author removes the `orchestrator-approved` label with every new push, and the merge
   checks that the verdict's `Reviewed commit:` equals the PR's current head (branch protection is not
   available on this plan, so this is a written rule).

## 5. Merge and deploy (coordinating session only)
Merge automatically only when ALL hold: the latest verdict is APPROVED for the current head commit, the
label is set, the tests passed, and the review says `Safety rules loosened: NONE`.

**The merge waits for the user** when ANY of these is true:
- a safety rule was loosened (allowlist, deny rule, gem check, budget);
- the PR adds a task, adds or changes a tap target or nav target, or touches `safety.py`, `TapGate`
  or the tap/swipe code in `device.py`;
- the PR switches on a task that was off, or changes a default in `config.yml`;
- the PR changes how the bot is started or stopped: the STOP / NO_RECONNECT / lock handling, the launch
  command in `supervisor.py`, or anything that would make live behaviour the default.

Note: `supervisor.py` always starts the bot with `--live`, so every restart is live (there is no
dry-run restart). Record how the bot and supervisor are currently running before you stop them.

Deploy order (never pull into the live checkout while the bot is running):
1. `gh pr merge <n> --squash --delete-branch`
2. Create the `STOP` file and wait until the bot and supervisor have exited. The bot checks for `STOP`
   between actions and while sleeping, so it normally exits within a minute. If either is still running
   after 5 minutes, stop and tell the user. Never kill processes and never delete lock files.
3. In the live checkout: `git pull --ff-only`. If it fails, stop and tell the user; never reset or force.
4. Delete the `STOP` file, then start `supervisor.py` with the same flags as before.
5. Watch the first cycle and report to the user, including anything the PR listed under
   "Not verified on the real game".

## Rollback
If a live run fails after a merge: create `STOP` first, tell the user, then revert through a PR
(`git revert` on a branch, reviewed like any other change). After a rollback the bot stays stopped
until the user agrees to a restart, because every restart is live. Then deploy as above.
