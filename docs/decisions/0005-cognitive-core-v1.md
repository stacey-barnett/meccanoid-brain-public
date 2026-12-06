# ADR 0005 — Cognitive Core v1

- **Date** — 2026-11-24 (America/Chicago)
- **Status** — Accepted. The reviewed implementation merged in PR #82. The November 24 rollout is recorded in PR #83.
- **Decider** — Stacey, after independent ChatGPT review
- **Dependency** — Intelligent Exploration merged as `c17f672`. PR #81

## Context

The robot can recognize arrivals, observe Explore recovery, and arbitrate unsolicited speech. Those parts have limited shared context. Cognitive Core needs to reuse their evidence and provide continuity between conversations.

## Decision

Host the Core in the existing Mac Brain. Keep a thread-safe expiring world state. Use Sentry’s existing recognition and frames, the configured HA speaker and Assist entities, read-only motion-safety state, and diagnostic events from Intelligent Exploration. Pi Explorer offers events through a bounded background handoff. The existing Interaction Director still does the live mode, availability, expiry and deduplication checks for speech. Existing gesture workers follow their usual admission and motion-safety checks.

Keep working memory in the existing conversation history and persist deliberate long-term memory in local SQLite. Voice and chat teach shared facts because neither establishes a verified speaker. Internal memory calls accept a verified subject ID when a trusted caller can supply one. Use bounded keyword retrieval and a short personality prompt with the existing local Ollama stream. Record selected, anonymous Explore outcomes at a bounded rate.

Derive the read-only display state from fresh observations and expiring reactions. The display exposes a generic attention target and relative gaze when available. It uses player state as playback evidence and keeps recognized identities and memory out of the display payload.

## Consequences

The master setting is opt-in. Missing observations suppress the affected initiative, and memory errors fall back to ordinary conversation. A successful recovery and verified progress are distinct from motion with unverified recovery. A repeated failure can prompt for help only after Explorer successfully requests idle and the Director sees an active, stationary idle state. The Core has no motion or mode write interface.

## Alternatives considered

A separate speech or vision service would duplicate ownership of those paths. Model-driven routine decisions would add latency and make it harder to explain why the robot spoke. SQLite keyword matching meets the expected memory scale.

## Follow-up and links

- [Architecture](../../ARCHITECTURE.md#cognitive-core-v1)
- [Interaction Director](0004-interaction-director.md)
- [Configuration, combined rollout, and rollback](../devices/mac.md#cognitive-core-v1)
