## Ticket

Linked Codex ticket or other issue:

## Summary

What changed, and why, in a few lines.

## Checklist

- [ ] This pull request is tied to a scoped ticket (or is docs-only and says so).
- [ ] The change matches [ARCHITECTURE.md](ARCHITECTURE.md) and any linked decision record. If the design itself changed, this pull request also updates those docs.
- [ ] Tests pass. Name the command you ran:
  - Targeted: `python3 -m unittest tests/test_<name>.py`
  - Official dry test (my-windows-pc): `powershell -File scripts\win\test.ps1`
  - Official dry test (Mac): `scripts/mac/test.sh`
  - Note: the official scripts run a subset of `tests/`, plus a read-only compile. If you added tests, run those files too.
- [ ] Safety-critical areas touched (STOP/ESTOP, heartbeat, watchdogs, Nano firmware, motor/servo control, motion-safety, navigation or steering, floor or obstacle avoidance, power protections, or Home Assistant actions that affect movement or safety):
  - [ ] None
  - [ ] Yes, listed here, and Stacey has given explicit per-change approval to merge or deploy:
- [ ] Secrets scan is clean (no passwords, tokens, keys, or Wi-Fi passwords).
- [ ] `CHANGELOG.md` and the matching `docs/` pages are updated, or this change does not need them.
- [ ] Deploy plan (the Grok Bot assistant's scripts only; Codex and ChatGPT do not deploy):
  - dry-run first: `scripts\win\deploy.ps1 --dry-run` or `scripts/mac/deploy.sh --dry-run`
  - then the real deploy, only if this change is approved to go live
  - rollback: `scripts/mac/deploy.sh rollback`, or restore the timestamped `.bak-…` files as in [rollback.md](docs/howto/rollback.md)
- [ ] Physical motion test needed? If yes, it still needs Stacey's explicit OK first and is not implied by merging this pull request.
