---
name: Codex ticket
about: A scoped coding task for Codex. Fill this in before work starts.
title: "[codex] "
labels: []
---

## Goal

What should be true when this ticket is done?

## Linked architecture

- Architecture section or heading:
- Decision record (ADR), if any:

## Files in scope

List the files or folders Codex may change.

## Out of scope

List what Codex must not touch.

## Safety-critical

- [ ] No. This does not touch STOP/ESTOP, heartbeat, watchdogs, Nano firmware, motor/servo control, motion-safety, navigation or steering, floor or obstacle avoidance, power protections, or Home Assistant actions that affect movement or safety.
- [ ] Yes. It touches one or more of those areas and **needs Stacey's explicit per-change approval** before merge or deploy. Name the areas:

## Acceptance criteria

- [ ] …
- [ ] Review against [ARCHITECTURE.md](../../ARCHITECTURE.md) and any linked decision record passes.
- [ ] Docs and `CHANGELOG.md` updated if the change is substantive.

## Tests to add or run

Name the tests to add, plus the commands to run. Dry tests never move the robot.

- Targeted unit tests, for example: `python3 -m unittest tests/test_<name>.py`
- Full local suite (optional, broader than the official scripts): `python3 -m unittest discover -s tests`
- Official dry test (my-windows-pc): `powershell -File scripts\win\test.ps1`
- Official dry test (Mac): `scripts/mac/test.sh`

The official scripts are read-only. They run a subset of the unit tests, then a compile or lint check. They do not run every file under `tests/`. If this ticket adds tests, say so here and run those files too.

Physical motion tests are not part of Codex work unless Stacey has given explicit permission for that test or bounded session.

## Reminders

- No secrets, tokens, keys, or Wi-Fi passwords in the branch, the pull request, or the chat.
- No SSH, Home Assistant, or production access. Codex does not deploy, restart services, or push to `main`.
- Deploys go only through the Grok Bot assistant's scripts, run by the Grok Bot assistant, dry-run first.
