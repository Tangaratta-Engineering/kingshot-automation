## What changed and why

## How it was tested
- [ ] Targeted tests: 
- [ ] Full suite run once: 

## Not verified on the real game

## Safety impact (the reviewer must confirm each)
- [ ] No new tap on Finish / Speedups / Stop / Buy / cancel / gem or price buttons
- [ ] Every tap still goes through `TapGate` (no coordinate-only taps)
- [ ] No allowlist, deny rule, gem check or budget was loosened (or it is called out here: )
- [ ] Dry-run is still the default; unverified tasks are still off in `config.yml`

## Review
Orchestrator verdict (comment + `orchestrator-approved` label) is required before merge.
