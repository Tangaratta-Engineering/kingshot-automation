# How changes get made (agents and humans)

Every change to the bot goes through a branch and a pull request. Nothing is committed straight to
`main` any more. The bot that plays the real game runs from the main working directory, so that
directory must only ever change by a reviewed merge.

## 1. Work on a branch, in its own worktree
- One branch per change: `feature/<short-name>` or `fix/<short-name>` or `docs/<short-name>`.
- Never edit files in `C:\Users\George\Documents\projects\kingshot` (the live checkout) and never
  switch its branch. Use a separate worktree:
  `git worktree add ..\kingshot-worktrees\<name> -b <branch> main`
  (agents launched with worktree isolation get one automatically).
- Run tests with the shared virtualenv from inside the worktree:
  `C:\Users\George\Documents\projects\kingshot\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider`
  (the full suite is slow and uses every core: run targeted files while working, the full suite once).
- Agents never run the bot, `adb`, or `kingshot.py`, and never touch the game or the emulator.

## 2. Commit
- Small, clear commits. Every commit message ends with:
  `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>` and
  `Claude-Session: <session url>` (use the line the session gives you).
- Never commit `captures/`, `logs/`, `screenshots/`, `user_screenshots/`, `state.json`, `.venv/`,
  or the STOP / NO_RECONNECT files (`.gitignore` covers them).

## 3. Open a pull request
- Push the branch and open a PR against `main`: `gh pr create --base main --fill` (use the template).
- Fill in: what changed and why, how it was tested, **what is not verified on the real game**, and the
  **Safety impact** section (see below).

## 4. Orchestrator review (required)
A `software-orchestrator` agent reviews every PR before it can merge. It must:
1. Read the diff (`gh pr diff`) and the files around it.
2. Run the relevant tests (the full suite for anything touching `safety.py`, `device.py`, `screens.py`,
   `runner.py` or a task).
3. Check the safety rules explicitly and say so in the review:
   - no new way to tap Finish, Speedups, Stop, Buy, the red cancel button, gem or price buttons;
   - no coordinate-only taps; every tap still goes through `TapGate`;
   - no loosened allowlist, deny rule, gem check or budget (a gem-check exemption or margin change
     counts as a loosening and must be called out);
   - dry-run still the default; `tech_research` and other unverified tasks still off in `config.yml`.
4. Post the verdict as a PR review comment starting with exactly one of:
   `ORCHESTRATOR VERDICT: APPROVED` or `ORCHESTRATOR VERDICT: CHANGES REQUESTED`,
   then add the label `orchestrator-approved` (or `needs-changes`).
   (GitHub does not let the account that opened a PR approve it, so the verdict comment and the
   label are the approval.)

## 5. Merge and deploy
- The coordinating session merges a PR when: the verdict is APPROVED, the label is set, the tests
  passed, and the review states that no safety rule was loosened.
- If the review says a safety rule WAS loosened, or the PR enables a task that was off, the merge
  waits for the user.
- Merge with `gh pr merge <n> --squash --delete-branch`, then update the live checkout with
  `git pull --ff-only` and restart the supervised bot (stop with the STOP file, start `supervisor.py`).
- A failed live run after a merge is fixed by a new PR, or reverted with `git revert` through a PR.
