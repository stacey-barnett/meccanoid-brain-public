# ADR 0002: Social Core read-only shadow observation

- **Date:** 2026-11-23 (America/Chicago). Revised 2026-11-23 to resolve the Grok Bot assistant's review R1–R10 with Stacey's decisions.
- **Status:** Accepted (2026-11-23, Stacey, after ChatGPT's independent review of `4fd8026`). Acceptance approves the design only; Stage A is a separate Codex ticket, and Stage B needs its own approval. Not approval to deploy.
- **Deciders:** Stacey, with the Grok Bot assistant as primary integrator; ChatGPT proposes architecture
- **Dependencies:** Offline Social Core Phase 1, PR #58, merged to `main` as `8cb2520` (2026-11-23); not deployed; ADR 0001 collaboration workflow
- **Review:** [Grok Bot review and resolutions](0002-social-core-shadow-mode-review.md)

## Context

Every robot voice today goes through Home Assistant `tts.speak` (`tts.kokoro`) to the same player, `media_player.barnett_pi5_voice_media_player`. Each producer decides on its own, with its own busy check:

| Producer | Code | Runs on | Busy check today |
|---|---|---|---|
| Sentry greetings, unknown-face greeting, sentry jokes | `mac/sentry.py` `say()` | Mac | in-process `BUSY_UNTIL` estimate |
| Roast opener, roasts, heckles | `mac/sentry.py` + `mac/roast.py` | Mac | `BUSY_UNTIL` |
| Explore jokes and vision quips (local Ollama) | `mac/sentry.py` + `mac/quips.py` | Mac | `BUSY_UNTIL` + HA player `playing` (quips) |
| Explore talk on arm moves and Explore end | `pi/explore_talk.py` via `pi/explore_arms.py` / `pi/explorer.py` | Pi | HA player `playing` or `buffering` |
| Flight watch (ADS-B announcements) | `pi/flight_watch.py` | Pi | own estimate + HA player state |
| Assist replies, including spoken shutdown confirmation | HA Assist → `mac/brain_v2.py` :8775 → HA TTS | HA / Mac | none (HA plays it) |

All busy checks fail open (an error counts as free). STOP (`script.meccanoid_stop`, `script.meccanoid_say_stop`) posts Pi `/stop` and then the brain; **it does not stop audio**, so speech already playing continues after STOP.

The Phase 1 Social Core (deterministic Social Coordinator and Speech Director, fake speaker) is merged but not deployed. Running speech producers must not be silently rerouted or replaced. The next useful evidence is whether the Social Core would make sensible decisions on real observations while the robot keeps operating normally.

## Decision proposed

Build Phase 2 as an **isolated, manually started, Mac-side read-only shadow evaluator**. It feeds the Phase 1 policy through serialized input and logs **hypothetical** decisions (`would_request`, `would_defer`, `would_suppress`, `expired`), never `delivered`. It never calls Home Assistant, TTS, media playback, motor/servo controls, motion-safety write endpoints, or any other action API. Existing speech, gestures, driving, STOP, ESTOP, heartbeat, and watchdogs remain unchanged.

### Fixed constraints (Stacey, 2026-11-23)

1. **No new Home Assistant API access in Phase 2** (R1), **except the Sentry-trial exception in the 2026-11-24 amendment below**. The shadow makes no HA calls of any kind, read or write. The existing Mac-to-HA rule (only Sentry's `say()` and its read-only player check) is unchanged. Speaker playback state and Assist listening state are therefore `unknown` to the shadow.
2. **No changes to motion-safety or its `/state` response** (R2). No new fields, endpoints, or timestamps on the Pi.
3. **Stage B inputs are limited to the existing Pi `GET /state` and Mac-local logs** (R3), plus the two HA entities in the amendment below. No SSH, no Pi log access at runtime, no new producer hooks.
4. **No change to any existing producer** (except the opt-in Sentry `seen` log line in the amendment below) (`sentry.py`, `brain_v2.py`, `explore_talk.py`, `explorer.py`, `flight_watch.py`) in Phase 2. Emitting events from a producer is a separate ticket with its own approval (Explore is a safety-critical area).

### Inputs and visibility (R3, R4, R8)

| Producer | Stage B signal | Visibility |
|---|---|---|
| Mode, STOP, ESTOP, heartbeat trip | Pi `GET /state` (`state`, `mode`, `run_s_left`, `last_trip_reason`) | Partial: sampled at 1 Hz, transitions shorter than one poll can be missed |
| Sentry greetings / jokes / unknown greeting | Mac `~/meccanoid-brain-v2/sentry.log` (`greet …`, `greet unknown`, `joke:`) | Request attempts only (the `-> True/False` is the HA call result, not proof of playback) |
| Roast opener / roasts / heckles | `sentry.log` (`roast opener`, `roast <target> #n`, `roast heckle`) | Request attempts only |
| Explore jokes and vision quips | `sentry.log` (`explore joke`, `explore quip`, `explore quip skipped`) | Request attempts and skips |
| Assist turns | Mac `~/meccanoid-brain-v2/brain_v2.log` `cid=… {route…, ms…}` lines | Turn processed (after the reply is computed). No listening, no playback start/end, no text |
| Explore talk | none (Pi `explorer.log`) | **Unobserved** in Stage B |
| Flight watch | none (Pi) | **Unobserved** in Stage B |
| Speaker playback / Assist listening | none (would need HA) | **Unknown** |

Unobserved producers are recorded as `unknown`, never inferred. The Stage B comparison source for "what the robot actually tried to say" is `sentry.log` plus `brain_v2.log` turn markers only (R8). Pi logs may be copied manually by the Grok Bot assistant **after** a run for Stage A fixtures; that is not a runtime input.

### Mode sessions (R2)

The shadow keeps a **provisional, shadow-local mode session**: a counter that increments when consecutive `/state` samples differ in `mode` or `state`, or when `run_s_left` increases (a restarted mode). Each session carries `certainty`:

- `observed` — both bounding samples arrived on schedule (gap ≤ 2.0 s).
- `uncertain` — a poll gap above 2.0 s, a failed poll, or shadow startup in a non-idle mode. Time-sensitive decisions inside an `uncertain` session are logged as `would_suppress` with reason `session_uncertain`.

A session is never presented as authoritative Pi state.

### Clock (R7)

- All scheduling, freshness, and expiry use the **Mac monotonic receipt time** at which the shadow read the sample or log line.
- **Receipt time is not observation time.** When a source carries its own time (a log line's `asctime`), record it separately as `source_time` and treat it as untrusted and advisory: never used for scheduling, freshness, or ordering decisions.
- `/state` carries no timestamp; its receipt time is the only time it has.
- Log-line `asctime` values and Pi wall time are diagnostic only. The heartbeat's existing 2.0 s `HB_TS_SKEW_S` bound is noted as the operational wall-clock agreement, but is not used for decisions.
- The 250 ms log-tail interval (revised from 1.0 s on 2026-11-24) is a **target polling interval, not a guaranteed event-age or delivery-latency bound**. A line can be older than that when read (the source process buffered it, the shadow was busy or backed off, or the file rotated).
- **Fresh vs. stale.** An observation is `fresh` only when it arrived on a normal on-schedule tail read or poll with no gap, overflow, or backoff since the previous one. Everything else is marked `stale` and **never triggers a social decision** (it may update counters and the trace only). `stale` includes: lines already present when the shadow starts; lines read after a log rotation or truncation reopen; lines and samples read during or right after a failure backoff or a tail/poll gap above 2.0 s; anything read after a queue overflow until the next clean cycle; and any observation whose age cannot be bounded.

### Privacy (R5)

- Recognized names are mapped in memory to **anonymous per-run tokens** (`p1`, `p2`, …; unknown faces `u1`, …). The map is never written and is discarded at exit. **Recognized names are never written to shadow logs.**
- Spoken text is not copied. Records keep producer, event kind, character count, and token only.
- Phase 1's `person_seen.name` is fed a token, not a name (a Stage A ticket may rename the field to `person_token`).
- No frames, audio, face data, secrets, or tokens are read or stored. Logs stay on the Mac; no cloud dependency.

### Ingress and provenance

A single shadow event loop owns Social Coordinator and Speech Director state. Adapters submit immutable, schema-versioned events into a bounded queue. Each event carries producer ID, producer-session (`boot` UUID per adapter start) and `seq` (the `hb_sender.py` pattern), event ID, Mac monotonic receipt time, event kind, provisional mode-session ID and certainty. Duplicate `(producer_session, seq)` and out-of-order samples are rejected. An adapter failure logs a health record and drops that adapter's events; it never blocks anything else.

### Resource and reliability limits (R6, R10)

| Item | Limit |
|---|---|
| Process | Own process, started by hand. Never inside `sentry.py`, `brain_v2.py`, `hb_sender.py`, `state_pub.py`, or any LaunchAgent. Run under `nice -n 10`. |
| `/state` poll | Every 1.0 s (≤ 1 Hz, same rate as Sentry's existing poll) |
| HTTP timeout | 1.0 s total per `/state` request; no retries within a poll |
| Failure backoff | After 3 consecutive failed polls, poll every 5.0 s until one succeeds; session becomes `uncertain` |
| Log tail | Target: read appended local Mac log lines every 250 ms (revised 2026-11-24; a target, not a latency bound). Local file reads only; the Pi `/state` and HA limits below are unchanged. Start at end of file; handle rotation/truncation by reopening; lines found at startup or after a reopen are `stale`; never write to the source logs |
| Event queue | 256 events; overflow drops oldest, logs a health record, and invalidates affected simulated state (see acceptance) |
| In-memory history | 10 minutes |
| Shadow log | `~/meccanoid-brain-v2/social_shadow/` on the Mac, JSON Lines, rotate at 5 MB, keep at most 4 files (20 MB total) and nothing older than 7 days |
| Enable / disable | Refuses to start unless `SOCIAL_SHADOW=1` is set in the environment of the manual command (default off). Manual start only; stop with Ctrl-C or `kill`. No auto-restart, no LaunchAgent, no deploy-script entry. |
| Run length | Stage B trial runs end on their own after 60 minutes unless restarted by hand |

Stopping or crashing the shadow has no effect on deployed services. The heartbeat (`hb_sender.py`, 3 s interval, 5 s trip) is never in the shadow's process.

### Known mismatches with live behavior (R9)

- **STOP vs. audio:** live STOP does not cut audio; Phase 1 holds and cancels speech on STOP. Shadow traces will differ from reality around every STOP. This is expected and is not a bug in either. Whether STOP should silence normal conversation is a Stage C question.
- **Fail-open vs. fail-closed busy:** live producers treat an unknown speaker as free; the shadow treats unknown as busy for unsolicited speech. Expect many `would_suppress` where the robot actually spoke.
- **Missing events:** Explore talk and flight watch are unobserved; Assist is visible only as processed turns; polling can miss sub-second modes and quick STOP/restart.
- **Incomplete speech visibility:** Sentry log lines are request attempts, not confirmed playback.

The shadow trace is evidence about policy decisions on partial real observations, not a record of robot behavior.

## Stages (separate tickets and PRs)

- **Stage A — offline behavioral evaluation.** Adapter parsers, tokenization, provisional sessions, and fixtures built from scrubbed copies of `sentry.log`, `brain_v2.log`, recorded `/state` samples, and (manually copied) Pi `explorer.log`/flight-watch logs. Unit and replay tests only. No network, no reads of live files, no system writes. Phase 1 schema additions (`producer_session`, `seq`, mode-session ID + certainty, person token) belong here.
- **Stage B — real-world read-only observation.** After Stage A is merged and Stacey approves a trial: the manually started shadow reads only Pi `GET /state` and the two Mac-local logs, with the limits above. Output is a shadow trace plus a short analysis. Stage B never changes producers and never touches HA.
- **Stage C — outside Phase 2.** Shared event transport, real speaker ownership, HA access, producer changes, or any `/state` change. Needs a new ADR, Stacey's explicit approval (per-change where safety-critical), and integration and rollback plans. No physical motion tests are justified by shadow work.

## Required tests/acceptance

- Stage A: dedup per producer session; adapter restart and `seq` reset; malformed and truncated log lines; log rotation; provisional session increments on mode/state change and `run_s_left` increase; `uncertain` on poll gaps and failures; STOP/ESTOP invalidation in simulation; expiry by monotonic receipt time; deterministic ordering of simultaneous events; bounded queue overflow; **queue overflow or a lost/missed mode observation (failed poll, gap above 2.0 s, dropped `/state` event) marks the affected mode session `invalid` and clears pending simulated speech scoped to it, so no decision is made on obsolete mode information until a fresh `/state` sample starts a new session** (testable: fixture drops a mode-change event or overflows the queue, then asserts zero `would_request` until the next fresh sample); **stale/historical lines (startup backlog, post-rotation, post-backoff, unbounded age) never produce `would_request`**; `source_time` recorded but unused for decisions; **no name ever appears in output** (fixture with names); no spoken text in output; no `delivered` claims.
- Static checks: no HA URL, token, or `/api/services` use; no Pi write endpoints (`/stop`, `/estop`, `/mode`, `/arm`, `/drive`, `/go`); no secrets; no LaunchAgent or deploy entry.
- Stage B: run/stop instructions; a trace analysis with event counts, would-speak vs. suppressed, duplicates, expired, `uncertain` sessions, and coverage per producer (including `unknown` producers).

## Consequences and alternatives

The shadow adds observability without becoming a fifth speaker or splitting ownership of the player. Its coverage is partial by design; gaps are reported as `unknown`. Alternatives rejected for now: replacing Sentry/Explore/Assist TTS; one-shot centralization of all speech and transport; always-on cross-host listeners; HA state polling from the Mac; adding fields to motion-safety `/state`.

## Open decisions (deferred to Stage C, not blocking Phase 2)

- Whether a future HA read-only exception or a motion-safety `/state` field is worth the approvals.
- Whether a human-issued motion STOP should suppress normal conversation, or only autonomous speech.
- Who owns the physical speaker once live integration is designed.

## Amendment 2026-11-24: Sentry-focused Stage B trial (authorized by Stacey, 2026-11-24 10:22 AM CT)

Stage A refuses unsolicited speech when speaker, listening, or conversation state is unknown, so Stage B is narrowed to **sentry mode** and given exactly two additions. Design: [Stage B observer proposal](../proposals/social-core-stage-b-observer.md).

**A. Opt-in Sentry recognition line** (`mac/sentry.py` + `mac/shadow_log.py`). Off unless `SENTRY_SHADOW_LOG=1` (in `sentry.env`); when off, nothing changes. When on, one line per frame with a face, after `look()` and before the greet decision:

```
2026-11-24 10:40:01,512 INFO seen <name|unknown> faces=<n> cos_sim=<0.000|None> obs_age_max_s=<0.00>
```

- `cos_sim`: v1 `faces.py` best cosine similarity (SFace 128-d normalized embeddings). Higher is better, range −1..1. A name is accepted only at `cos_sim >= 0.45` **and** at least 0.06 above the runner-up; otherwise the face is `unknown` (which can still show a high `cos_sim`). Confirmed from the v1 `faces.py` source (copy dated 2026-11-16); the Mac runtime copy was not re-read.
- `obs_age_max_s`: upper bound on observation age when written, Mac monotonic: `(monotonic at log − monotonic just before look()) + 1.5`, where 1.5 = camstream `max_age` 1.0 (measured from Mac receipt) + 0.5 Pi capture-to-Mac transport margin. It is never wall-clock or cross-host.
- Names appear only where `greet <name>` lines already put them (local `sentry.log`). The shadow converts them to per-run tokens and never writes them.
- **Observation vs. outcome:** `seen …` is the only Sentry trigger. `greet …`/`roast …` lines are speech **outcomes** written after `say()` returns and are comparison-only; they never become candidates. Shadow age for a `seen` event = `obs_age_max_s` + tailer write age; above 2.0 s it is stale.

**B. Read-only HA exception (shadow observer only).**

- **Allowed:** `GET /api/states/media_player.barnett_pi5_voice_media_player` and `GET /api/states/assist_satellite.barnett_pi5_voice_assist_satellite` only, each at most once per second, using the existing local `HA_PUB_TOKEN` from `ha_pub.env` (never logged, never leaves the Mac). No other entity, endpoint, websocket, or service call. The old `barnett_pi_voice_*` entities (unavailable since 2026-11-20) are excluded.
- **Unknown immediately** on a failed read, a stale read (older than the 2.0 s context window), or any unrecognized state.
- **Mapping:** satellite `listening`/`processing`/`responding` → conversation active; satellite `listening` → listening; satellite `responding` or player `playing`/`buffering` → speaker busy; player `idle`/`paused`/`off`/`standby` with satellite `idle` → speaker idle.
- **Verified 2026-11-23 8:04 PM CT** (read-only, one Assist turn): satellite went `idle` → `listening` (2.9 s) → `responding` (2.3 s) → `idle`, with each change visible within 0.5 s. `processing` was not seen (skipped or under 0.5 s), so it must not be required. **The media player stayed `idle` throughout the Assist reply**, so satellite `responding` is the only busy signal for Assist speech. Whether the player shows `playing` for `tts.speak` announcements (Sentry, Explore talk, flight watch) was not verified.

No Sentry deployment or restart is authorized by this amendment; enabling `SENTRY_SHADOW_LOG` and running a trial need separate authorization.

## Amendment 2026-11-24: 250 ms local log tail (authorized by Stacey, 2026-11-24 11:05 AM CT)

The Mac-local log tail target is now 250 ms instead of 1.0 s, as implemented in PR #64 (`TAIL_PERIOD_S = 0.25`). It is a target, not a latency bound. Unchanged: Pi `GET /state` at most 1 Hz, each HA entity read at most 1 Hz, 1.0 s HTTP timeout, and the 2.0 s freshness cutoff. A pending Pi or HA read never blocks the local tail.

**Accepting this ADR authorizes no implementation, deployment, or live activity by itself.**
