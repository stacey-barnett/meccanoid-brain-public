# ADR 0003 — Opt-in Sentry arrival greetings

- **Date** — 2026-11-24 (America/Chicago)
- **Status** — Accepted (2026-11-24, Stacey; PR #72 merged as `e55ac35`)
- **Deciders** — Stacey, with the Grok Bot assistant reviewing

## Context

Sentry can repeat a known greeting every 30 seconds while the same person stays in view. [Stage B trial 1](../trials/social-core-stage-b-trial-1.md) observed that difference from Social Core and confirmed that Home Assistant can see Sentry player activity and Assist conversation state.

## Decision

`SENTRY_SOCIAL_GREETINGS=1` makes the shared Social Core greeting policy decide whether Sentry offers a greeting through its existing Kokoro call. Sentry remains the sole greeting producer. A known person gets one opportunity per arrival and at least 30 seconds between attempts. Unknown faces share a 30-second cooldown.

Departure requires 15 seconds of continuous negative evidence. A valid empty frame or a frame with one different recognized person can supply that evidence. Recognition failure, an ambiguous frame, stale evidence, or a gap greater than two seconds interrupts the absence window. The recognizer identifies only the largest face. A session change does not establish departure. Sentry keeps its greeting state in memory until the process restarts.

Before a greeting, Sentry checks the configured HA media player and the existing Assist satellite through their state GETs. The request needs suitable idle states and a current Sentry mode, age estimate, and existing local speaker guard. The camera age estimate uses the same estimated 1.5-second allowance as the recognition log. A busy or unknown read skips the opportunity. A call attempt consumes the cooldown because a failed call can still have reached HA. Alerts, jokes, and existing gesture gates continue on the existing path.

## Consequences

A greeting can be skipped when someone arrives during a conversation or while a read is unavailable. The policy has no queue, so busy arrivals do not produce delayed greetings. HA state is sampled and can change before the TTS call. The existing STOP behavior and motion-safety interlocks still apply.

## Alternatives considered

The offline Speech Director assumes a playback ID for attributed cancellation. This rollout uses the existing Sentry call and a preflight idle check because that call provides a request result and no playback ID.

## Follow-up

After review and separate owner approval, the Grok Bot assistant can run the standard my-windows-pc dry run and verify this change targets only Sentry. Deploy with the flag unset first. Set `SENTRY_SOCIAL_GREETINGS=1` in the Mac runtime’s `sentry.env` and restart Sentry only when activation is approved. To roll back the policy, set the flag to `0` and restart Sentry. Use the timestamped deploy backup if code rollback is needed. Any physical test requires its own authorization.

## Links

- [Architecture](../../ARCHITECTURE.md)
- [ADR 0002 and Stage B](0002-social-core-shadow-mode.md)
- [Deploy a change](../howto/deploy-a-change.md)
