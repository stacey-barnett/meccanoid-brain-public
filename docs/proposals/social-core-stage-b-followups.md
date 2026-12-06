# Social Core Stage B follow-ups (after trial 1)

Status: proposal. Nothing here changes live behavior. Results: [trial 1](../trials/social-core-stage-b-trial-1.md).

## Gestures (trial procedure)

- Keep the shared actuator power rail physically off during stationary trials. That is what blocked all 10 `/arm` attempts in trial 1.
- Before entering Sentry mode, check that the dashboard toggle **Arm gestures (sentry + roast)** is OFF.
- `SENTRY_GESTURES=0` alone is not enough. In `mac/settings.py` it only sets the default for `sentry_gestures`, and `all_settings()` uses that default only when the HA read of `input_boolean.meccanoid_sentry_gestures` fails or returns an unrecognized value. When HA answers `on`, gestures stay on.
- Abort the trial (STOP) if any `gesture` line appears in `sentry.log`.

## Greeting policy (offline in Social Core only; live Sentry unchanged)

- Greet a known person on arrival, not repeatedly while they stay visible.
- A person counts as departed only after 10–15 s of confirmed absence: fresh recognitions with no match for them. Missing, failed or stale recognition never establishes departure.
- Minimum 30 s per-person greeting cooldown, even after a confirmed departure and return.
- All unknown faces share one 30 s cooldown.

## Freshness

- Keep the 2.0 s cutoff.
- Add lightweight monotonic timing to the opt-in `seen` line:
  - Mac JPEG receipt age
  - recognition processing time
  - camera retrieval path (stream or snapshot fallback)
- The observer already records tail delay (`write_age_s`).
- JPEG receipt age is when the Mac received the frame, not when the camera exposed it. Keep the two apart.
- Defer camera protocol changes (capture timestamps, frame IDs) until these measurements show they are needed.

## Observer shutdown and reporting

- Handle SIGTERM like Ctrl-C, so the observer always writes its summary.
- Launch it in the foreground of a tmux session, so Ctrl-C works. (A non-interactive `nohup … &` job ignores SIGINT.)
- Report unique recognitions and their final decisions separately from repeated policy updates (trial 1 had 97 recognitions and 159 updates).

## Plan

**The Grok Bot assistant (docs, done in this PR):** this proposal, the trial 1 record, the updated trial procedure, and the CHANGELOG entry. The Grok Bot assistant also runs the pre-flight checks for any future approved trial.

**Codex (offline PRs, no live behavior change):**
1. `social_core/shadow_live.py`: SIGTERM/SIGHUP handler that ends like Ctrl-C and writes the summary. Tests only, observer-only.
2. `social_core/shadow_live.py` report: per-recognition final decision counts (unique observations) separate from policy-update counts, plus the comparison-count definition in the summary. Offline.
3. Social Core coordinator plus replay fixtures: arrival greeting, 10–15 s confirmed-absence window (stale or missing recognition can't end presence), 30 s per-person cooldown, and a shared 30 s unknown cooldown. Re-run against the trial 1 trace offline. Live Sentry is unchanged.
4. `mac/shadow_log.py` plus `mac/sentry.py` (opt-in line only): add `rx_age_s`, `look_s` and `path=stream|snap` to the `seen` line, and parse them in `shadow_adapters.py`. Code and tests only. Deploying it is a separate approval.

**Needs Stacey's decision:**
- An absence window of 10 s or 15 s.
- Whether Codex item 4 is worth a later Sentry deploy.
- Whether a second trial should wait for items 1–2, or run now under the updated procedure.
