# Social Core Phase 2, Stage A

Stage A runs the [ADR 0002](../decisions/0002-social-core-shadow-mode.md) behavioral evaluation against synthetic or sanitized offline fixtures. The evaluator passes eligible evidence to the Phase 1 Social Coordinator and Speech Director with a replay clock and an in-memory speaker. The trace describes what the policy would request, defer, suppress, or expire.

## Run the offline fixture

From the repository root with Python 3.9 or newer:

```sh
SOCIAL_SHADOW=1 PYTHONDONTWRITEBYTECODE=1 python3 -m social_core.shadow_replay
SOCIAL_SHADOW=1 PYTHONDONTWRITEBYTECODE=1 python3 -m social_core.shadow_replay - < examples/social_shadow_stage_a.jsonl
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p 'test_social*.py'
```

The default command reads the checked-in example and streams JSON Lines to stdout. Use stdin for a separate, already sanitized fixture. Prepare fixtures offline. Include only the fields needed for the evaluation and substitute invented identities and text for shared examples. The Phase 1 replay command and fixture format are documented separately in the [Phase 1 guide](social-core-replay.md).

## Fixture format

Each JSON line represents one read cycle at an increasing monotonic receipt time `at`, in seconds. `reads` contains at most one read per producer. A read supplies `producer`, `boot` (a distinct UUID per adapter start), optional `status`, and `records`. An empty read records a tail check with no appended lines. A cycle with no reads advances time. Record sequences start at 1 within each boot. The explicit `restart` status activates a new UUID and resets that producer's sequence. Old or reused boot IDs, repeats, and out-of-order sequences are rejected.

| Producer | Record fields in addition to `seq` | Evidence |
| --- | --- | --- |
| `pi_state` | `sample` with `mode`, `state`, `run_s_left`, and `last_trip_reason` | Recorded Pi state shape. The evaluator keeps only the mode, state, countdown, and allowlisted trip category. |
| `sentry` | `line`, `age_bound_s` | Recognized and unknown greetings, Sentry jokes, roast opener/roasts/heckles, Explore jokes and quips, and skipped quips. |
| `explore_talk` | `line`, `age_bound_s` | Explore talk attempts, skips, and failures for start, phew, edge, strut, and end cues. |
| `flight_watch` | `line`, `age_bound_s` | Flight announcement attempts. |
| `assist` | `line`, `age_bound_s` | Processed turn markers, including shutdown turns. A turn marker supplies neither a reply candidate nor speaker or listening evidence. |
| `simulation` | `signal` with `kind` and its fields | `speaker` (`state`), `listening` and `conversation` (`active`), `person_seen` (`name`, `confidence`), `person_left` (`name`), and `reply` (`text`). These inputs let the fixture test competing requests and speaker ownership. |

Log lines use `YYYY-MM-DD HH:MM:SS,mmm LEVEL message` as in the producer code. The parsers retain the timestamp as advisory `source_time`. Character count reflects the text visible in the source line and is omitted when the source has no text. A successful call result is evidence of an attempt. Malformed candidate lines produce a health record without echoing their contents.

A log record needs an independently bounded observation age, expressed as `age_bound_s` relative to receipt. Synthetic records can specify that bound explicitly. For generated quips it must cover the original observation as well as processing time. A source timestamp or the polling cadence alone supplies no such bound. Missing, null, or greater-than-two-second bounds make log observations stale. Samples from the timestamp-free Pi fixture and direct simulation use receipt time by default.

## How the evaluator handles gaps and competition

- A normal read follows the previous read within 2 seconds. Startup log backlog, `rotated` or `truncated` reads, gaps, and the first read after `failed` or `backoff` are stale. Stale records provide trace evidence only. They cannot request speech or refresh social context.
- The single event loop stages up to 256 immutable envelopes. When a cycle overflows, it drops the oldest envelopes, logs the loss, and marks retained events from that cycle stale. A lost Pi sample, sequence gap, failed poll, or overflow invalidates the current mode session and clears its pending simulated speech. Only a later fresh Pi sample can establish a new provisional session.
- A mode/state change or a countdown increase starts a new provisional session. Startup in an active mode stays `uncertain` until an on-time change gives evidence of a new session. Two on-time idle samples establish an idle baseline. A fresh sample after invalidation anchors a new session at its receipt time. Short transitions between samples can still be missed.
- At each shared timestamp, the evaluator applies Pi state and simulated activity before speech candidates. It retains fixture order among candidates. The Speech Director arbitrates once per cycle and prioritizes conversational speech, then social speech, then commentary. Only synthetic inputs can establish speaker and listening state. Those inputs age out after 2 seconds. Unknown speaker state suppresses unsolicited speech. Held requests expire against the replay clock, with 5 seconds for log-derived commentary and 8 seconds for log-derived greetings and synthetic replies. Phase 1 governs synthetic presence and greeting timing.
- In-memory policy history ages out after 10 minutes. Provenance for pending or active simulated requests stays available for later decisions about those requests.
- A fresh STOP or heartbeat trip clears simulated requests and holds speech through repeated idle reports. ESTOP also latches the hold. A subsequent fresh sample showing the latch cleared and a new non-idle mode can resume simulated policy evaluation. The trace describes simulated cancellation. The deployed robot's normal STOP leaves live audio playing.

## Read the trace

Event and speech records carry the schema version, producer, boot UUID, sequence, generated event ID, receipt time, freshness, and provisional mode-session ID and certainty. The speech record's `would_request` means the in-memory policy would dispatch that request at this cycle. `would_defer`, `would_suppress`, and `expired` give the reason, and a discard or cancellation can also carry an `effect`. A cancellation refers to a previous hypothetical request. Health records explain adapter errors, duplicates, stale reads, and dropped envelopes. The coverage records mark absent producers `unknown`.

Each run creates its own `p1`, `p2`, … tokens for recognized people. Unlinked unknown-face observations receive individual `u1`, `u2`, … tokens. Raw names, speech, Assist correlation IDs and arguments, aircraft identifiers, and trip details stay out of the trace. The source data is processed in memory and the CLI writes only to stdout. Treat these traces as fixture-based policy evidence.

Stage A has no deploy entry or runtime dependency on Pi or Home Assistant. To stop replay, end the command. Rollback is a source revert. Stage B requires a separate owner-approved trial after review.
