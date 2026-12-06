# Social Core Phase 1

The Social Core is a Mac-side prototype for deciding when Meccanoid should speak. It uses synthetic observations, an injected clock, and a fake speaker that records playback as state. Kokoro remains the intended placeholder voice for a later integration. The replay runs with Python 3.9 or newer and the standard library.

[Phase 2 Stage A](social-core-stage-a.md) provides a separate offline replay of adapter fixtures with provisional mode sessions and privacy-safe traces.

## Replay locally

From the repository root:

```sh
python3 -m social_core.replay
python3 -m social_core.replay examples/social_core_demo.jsonl --personality quiet --seed 0
python3 -m social_core.replay - < examples/social_core_demo.jsonl
python3 -m unittest discover -s tests -p test_social_core.py
```

Each JSON Lines event requires `at` (seconds on the replay clock), `kind`, `source`, and `id`. Give each event a unique ID within its source. Events use chronological order. At a shared timestamp, updates are applied in file order and then the Speech Director selects one request. An explicit `tick` advances playback and expiry during otherwise quiet periods. Invalid input produces a line-numbered error before any events replay. Use synthetic names and text in shared examples.

| Event | Additional fields |
| --- | --- |
| `speaker` | `state` with value `idle`, `busy`, or `unknown`. A synthetic `busy` event represents external playback. Fake playback started by the Director gets its own ID. |
| `mode` | `mode` with value `idle`, `explore`, `sentry`, `follow`, `patrol`, `roast`, or `gamepad` |
| `listening`, `conversation` | Boolean `active`. Listening means the person is speaking. Conversation also covers pauses and reply playback. |
| `person_seen` | `person_id`, `name`, and `confidence` from 0 to 1 |
| `person_left` | `person_id` |
| `obstacle` | `obstacle_id` and `confidence` from 0 to 1 |
| `reply` | `text` for a synthetic conversational reply |
| `tick`, `stop`, `estop`, `estop_cleared` | No additional fields |

Presence and obstacle observations can include `observed_at` at or before `at`. It defaults to `at`. Recognition and obstacles require confidence of at least 0.75. Person observations expire after 15 seconds and obstacle observations after 6 seconds. A current observation can refresh a person's presence. A confirmed departure or expiry invalidates an undelivered greeting.

## How decisions reach the speaker

```mermaid
flowchart LR
    Events["Synthetic events and replay clock"] --> Social["Social Coordinator"]
    Social -->|"Selected speech request"| Director["Speech Director"]
    Events -->|"Simulated speaker state"| Speaker["Fake speaker"]
    Director <-->|"State, start, cancellation"| Speaker
    Director -->|"Playback decisions"| Social
```

- **Social Coordinator** tracks mode, presence, recent obstacles, conversation, delivered greetings and remarks, and the time of the last social or conversational interaction. It selects short templates using a seeded random number generator. Repeated obstacles stay quiet, and a delivered greeting starts that person's cooldown even if they leave and return. The history holds 32 recent events.
- **Speech Director** accepts structured requests with priority, creation and expiration times, source and event ID, and optional deduplication key, cancellation eligibility, and voice metadata. The default queue holds eight requests. Conversational speech outranks social speech and commentary, with first-in order within a priority. A full queue admits higher-priority speech by dropping a lower-priority request.
- **Playback rules** allow one active utterance. Optional commentary is suppressed when the person is speaking, a conversation is active, or the speaker is busy or unknown. A user speaking can interrupt eligible Social Core playback. Social requests can wait for an idle speaker and a quiet interval until they expire. A mode change clears pending speech and requests cancellation of eligible owned playback.
- **Personality** changes how often fresh observations are worth a remark. None of the profiles schedules jokes or speech on a timer.

| Personality | Minimum silence | Spontaneous starts at least this far apart | Greeting cooldown | Obstacle repeat window |
| --- | ---: | ---: | ---: | ---: |
| Quiet | 4 s | 25 s | 120 s | 35 s |
| Balanced (default) | 2 s | 12 s | 60 s | 20 s |
| Chatty | 1 s | 6 s | 40 s | 10 s |

Quiet allows greetings and direct replies while omitting obstacle commentary. Balanced and Chatty can use an occasional dry line about a fresh obstacle. The quiet intervals apply to spontaneous speech. Conversational speech still waits for the user to stop speaking and for the speaker to be available.

### STOP and resume

A simulated STOP clears pending requests, requests cancellation of eligible owned playback, and holds new Social Core speech while the mode is Idle. Repeated `mode=idle` updates preserve that hold. The replay lifts it on a confirmed new non-idle mode event. Speech discarded at STOP stays discarded. Simulated ESTOP adds a latch, so `estop_cleared` must arrive before the new non-idle mode. The clear event alone leaves the speech hold in place. In the replay, `mode` events stand for confirmed transitions. An integration must distinguish those transitions from periodic status reports.

### Speaker ownership

- `state()` reports the shared speaker as idle, busy, or unknown. A busy status can carry a playback ID if the adapter can attribute the current audio. External Assist audio and unattributed playback both block dispatch. An idle status confirms that the speaker is free and that unresolved start requests cannot still begin playing.
- `start(request)` rechecks availability when taking ownership and returns an ID unique to that playback. A refusal confirms that playback was never accepted. An ambiguous start leaves the Director waiting for confirmed idle.
- `cancel(playback_id)` applies only to the eligible active request whose ID matches current playback. The adapter must recheck ownership at the point of cancellation so an intervening Assist takeover stays untouched. A successful result confirms the targeted playback ended. A refusal or exception leaves the Director waiting for idle without repeated cancellation attempts. An adapter that has only a player-wide stop exposes cancellation as unavailable.

These rules govern simulated speech only. The prototype includes a fake speaker and leaves the Home Assistant adapter for later review.

## Example output

The default replay starts in Explore, encounters a chair twice, and yields to a person speaking. Later a mode change invalidates a deferred greeting. A fresh arrival in Idle gets one greeting. Selected lines from the trace:

```text
001.000s obstacle explore/chair-1 {"confidence": 0.94, "obstacle_id": "chair"}
    decision comment (new obstacle observed)
    speech delivered [commentary] explore/chair-1: "I wonder what's on the other side." (speaker accepted playback)
002.000s obstacle explore/chair-2 {"confidence": 0.96, "obstacle_id": "chair"}
    decision silent (repeated obstacle)
002.500s listening assist/mic-open {"active": true}
    speech cancelled [commentary] explore/chair-1: "I wonder what's on the other side." (user speaking)
003.000s person_seen recognition/alex-1 {"confidence": 0.96, "name": "Alex", "person_id": "alex"}
    decision defer (wait for the user's conversation)
004.000s reply assist/reply-1 {"text": "Sure, I'll keep you company."}
    speech delivered [conversational] assist/reply-1: "Sure, I'll keep you company." (speaker accepted playback)
007.000s mode mode/idle {"mode": "idle"}
    speech discarded [social] recognition/alex-1: 'Hi, Alex! Good to see you.' (mode changed)
014.000s person_seen recognition/alex-2 {"confidence": 0.98, "name": "Alex", "person_id": "alex"}
    speech delivered [social] recognition/alex-2: "Hey, Alex! Glad you're here." (speaker accepted playback)
075.000s tick clock/quiet-house {}
    decision silent (no new observation)
```

## Future integration for review

| Current speech producer | Possible integration |
| --- | --- |
| Mac [Sentry](../../mac/sentry.py) | Submit timestamped recognition observations. Route new greetings through the Director instead of calling the existing `say()` path for those greetings. |
| Mac [vision quips](../../mac/quips.py) | Its Sentry caller could submit optional commentary linked to the frame capture time and Explore mode. Discard a result that arrives after the observation or mode expires. |
| Pi [Explore talk](../../pi/explore_talk.py) | Report exploration events asynchronously. Pi exploration and arm handling can continue while the Mac is unavailable or deciding whether to speak. |
| Mac [brain_v2](../../mac/brain_v2.py) and Home Assistant Assist | Feed listening, turn, and playback status to the Director. Assist retains ownership of its replies until a playback design is reviewed. |
| Home Assistant Kokoro | A future adapter would implement the playback ID contract. Assist and other Home Assistant media remain external owners. |

### Planned event sessions and time

At the adapter boundary, carry a schema version, stable producer ID, producer session ID, event ID, observation timestamp, and event kind. A sequence number can serve as the event ID. Start a new producer session on restart or clock reset. Authenticate the producer at the transport boundary and deduplicate by `(producer_id, producer_session_id, event_id)`. Use per-producer sequence where available to recognize stale state updates. Observations retain their original source and confidence. An async result such as a quip carries the event ID and timestamp of its source observation, even if a different producer formats the line.

Give each confirmed mode run a unique session ID from the authoritative mode source. Include it on mode-scoped observations and derived requests. STOP or ESTOP invalidates the current session and its pending speech. Only an authoritative new non-idle transition can resume speech after STOP. ESTOP also requires an authoritative clear. Delayed work from an old mode or producer session is discarded. If Assist supplies a turn ID, carry it on listening and reply events so a delayed reply can be tied to its original turn.

All queue deadlines and cooldowns use the Mac coordinator's monotonic clock. Record receipt time separately from observation time. Same-clock sources can provide timestamps directly. For remote producers, use a session-scoped clock offset and uncertainty bound derived from timed round trips. Refresh the bound as clocks drift or connections reset. Use the earliest plausible capture time for expiry, so delayed delivery never extends an observation's lifetime. Suppress time-sensitive speech when clock reset, delay, or uncertainty prevents establishing freshness. Wall-clock time can help diagnose events while monotonic time controls scheduling. Phase 1 uses a single replay clock and carries no cross-host event transport.

**Open questions for review**

- Which Assist and media-player signals can prove ownership, confirm idle, and target an individual playback? Which sources can publish authoritative mode transitions?
- What clock uncertainty and reorder limits are practical for Mac and Pi observations? Timer settings and observation windows need real-world calibration after integration approval.
- What person identity and confidence information can Sentry share with the Coordinator using only short-term in-memory context? Which other direct TTS paths must join the same playback policy?

The prototype runs by invoking the replay command and has no runtime services to roll back. Future adapter work requires review and the owner's approval. Any physical-motion test requires separate explicit authorization.
