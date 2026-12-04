## What changed and why

## How it was tested
- [ ] Targeted tests: 
- [ ] Full suite run once: 

## Not verified on the real game

## Safety impact (the reviewer must confirm each)
- [ ] No new tap on Finish / Speedups / Stop / Buy / cancel / gem or price buttons
- [ ] Every tap still goes through `TapGate` (no coordinate-only taps)
- [ ] No allowlist, deny rule, gem check or budget was loosened (or it is called out here: )
- [ ] The bot is still dry-run unless started with `--live` (no config switch); tasks that have never run on the real game stay off in `config.yml` until the user approves switching them on
- [ ] Adds a task / adds or changes a tap target / touches `safety.py`, `TapGate` or `device.py` tap code / changes `config.yml` defaults (if ticked, the merge waits for the user)

## Review
A different agent must post `ORCHESTRATOR VERDICT: APPROVED` (with `Safety rules loosened: NONE`) and set the
`orchestrator-approved` label for the current head commit before merge.
