# ADR 0006 — ESTOP recovery policy

- **Date** — 2026-12-01 (America/Chicago)
- **Status** — Proposed. Owner decision pending.
- **Decider** — Stacey, with the Grok Bot assistant reviewing

## Context

`/stop` requests normal `SAFE_IDLE`. `/estop` requests `ESTOP`. The October 30, 2026 design authorized healthy-heartbeat mode commands to auto-arm from idle or ESTOP without a separate arming step. The source at the December review baseline still permits this, and token-authorized `/go` can also arm after heartbeat recovery. S01 and S02 were reproduced offline. [Safety review](../../ARCHITECTURE.md#december-2026-safety-review) · [Motion-safety source](../../pi/safety.py)

## Decision to make

**Recommendation pending owner acceptance.** Require a distinct, authenticated operator reset to leave ESTOP. Verify zero-command acknowledgement and healthy transport before entering stationary, disarmed `SAFE_IDLE`. Require a subsequent authorized arming or mode command. Mode selection, heartbeat recovery, and service restart should not count as reset or resume a previous command. Specify how reset eligibility survives a restart and how the operator sees a refusal.

Keep normal STOP and independent hardware watchdogs. Transport recovery clears only the transport fault. The S01/S02/S04 implementation retains the historical ESTOP policy while this proposal is pending.

## Consequences

A distinct reset makes operator intent observable and requires checking dashboard, voice, and gamepad paths for compatibility. Retaining auto-arm preserves the current workflow. It requires a rationale for treating mode selection as sufficient intent to leave ESTOP.

## Alternatives considered

- Keep the existing healthy-heartbeat re-arm paths and document their authorization and feedback.
- Require a distinct reset into a stationary state and a subsequent authorized arming or mode command.

## Follow-up

Resolve S01 and S02 behavior and review S04 transport-fault policy with this decision. Record acceptance criteria for normal STOP, authenticated and unauthenticated paths, heartbeat loss and recovery, restart, and command contention. Any implementation, production rollout, or agent-initiated motion test needs its applicable separate owner approval. [Repository approval rules](../../AGENTS.md#non-negotiable-physical-safety)
