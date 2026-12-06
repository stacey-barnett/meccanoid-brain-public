# the Grok Bot assistant review: ADR 0002 Social Core read-only shadow

- **Date:** 2026-11-23 (America/Chicago)
- **Reviewer:** The Grok Bot assistant, lead/gatekeeper per ADR 0001
- **Reviewed:** PR #61 (`design/social-core-shadow-phase2`) against `main` at `8cb2520` (Phase 1, PR #58, merged)
- **Scope:** design review only. No runtime code, deploy, restart, or merge.
- **Status:** All findings R1–R10 resolved in the revised [ADR 0002](0002-social-core-shadow-mode.md) and `ARCHITECTURE.md`, using Stacey's decisions of 2026-11-23. ChatGPT's independent review confirmed this at `4fd8026`; Stacey accepted ADR 0002 on 2026-11-23 with two clarifications (tail interval is a target, not a latency bound; stale observations never trigger; overflow/lost mode observations invalidate simulated state), now in the ADR.

## Resolutions (R# → resolution)

| # | Finding | Resolution in ADR 0002 |
|---|---|---|
| R1 | New Mac-to-HA reads conflict with the existing rule | Fixed constraint 1: no new HA API access in Phase 2, read or write. Speaker and Assist listening state are `unknown`. Mac-to-HA rule unchanged. |
| R2 | "Authoritative mode-session ID" does not exist; adding one changes motion-safety | Fixed constraint 2: no motion-safety or `/state` change. "Mode sessions": provisional shadow-local counter (mode/state change or `run_s_left` increase) with `observed`/`uncertain` certainty; gap > 2.0 s or failed poll → `uncertain` → time-sensitive output suppressed. |
| R3 | Explore/Sentry adapters cannot be read-only today | Fixed constraints 3–4 and "Inputs and visibility": Stage B reads only Pi `GET /state`, `sentry.log`, `brain_v2.log`. No producer changes; producer hooks are a separate approved ticket. |
| R4 | Producer list incomplete | "Context" table lists all six producer groups: Sentry greetings/jokes, roasts, Explore jokes/quips, Explore talk, flight watch, Assist. Visibility table marks each. |
| R5 | Names vs. privacy | "Privacy": anonymous per-run tokens (`p1…`, `u1…`), in-memory map discarded at exit, names never written, no spoken text copied; Phase 1 `person_seen.name` fed a token. Test: no name in output. |
| R6 | Load on live loop; process placement | "Resource and reliability limits": own manual process, `nice -n 10`, never in `hb_sender`/`sentry`/`brain_v2`/`state_pub`/LaunchAgent; `/state` 1 Hz, 1.0 s timeout, backoff to 5.0 s after 3 failures. |
| R7 | Clock source and bounds | "Clock": Mac monotonic receipt time for all decisions; `/state` observation time = receipt time; log `asctime` and Pi wall time diagnostic only; source times recorded separately as advisory; 1.0 s tail is a target interval, not a bound; stale/unbounded-age observations never trigger (clarified at acceptance). |
| R8 | No defined comparison source | "Inputs and visibility": comparison source = `sentry.log` request attempts + `brain_v2.log` turn markers; Pi logs only copied manually after a run, for Stage A. |
| R9 | STOP does not cut audio | "Known mismatches with live behavior": STOP/audio mismatch, fail-open vs. fail-closed busy, missing events, incomplete speech visibility all documented; STOP-vs-conversation deferred to Stage C. |
| R10 | ADR index; log caps; off switch | ADR index row added in `docs/decisions/README.md`. Logs: JSONL, 5 MB × 4 files (20 MB), 7 days max. Off by default: refuses to start without `SOCIAL_SHADOW=1`; manual start only; 60-minute self-stop; Ctrl-C/kill to stop. |

Stage A (offline behavioral evaluation) and Stage B (real-world read-only observation) are now separate stages with separate entry conditions. Roles and approval rules are unchanged.

## Original review (2026-11-23, before revision)

### Verdict

**Approve with changes.** The shadow-only direction is right: it adds evidence without adding a fifth uncoordinated speaker, and it leaves STOP/ESTOP, heartbeat, and motion untouched. But the ADR assumes signals that do not exist today (a Pi mode-session ID, an Explore event feed, Assist listening state, a Sentry recognition event), misses two existing speakers, and would add Mac-to-HA runtime reads that the current rules do not allow. Fix items R1–R5 below before accepting; R6–R10 can be folded in or tracked as Stage A ticket requirements.

### What exists today (verified in `main`)

Every robot voice goes to the same HA player, `media_player.barnett_pi5_voice_media_player`, through HA `tts.speak` with `tts.kokoro`. Each producer decides on its own:

| Producer | Where | Busy check | Clock |
|---|---|---|---|
| Sentry greetings, unknown greeting, jokes, roast, explore jokes, explore vision quips | `mac/sentry.py` `say()` (roast lines from `mac/roast.py`, quips from `mac/quips.py` via local Ollama) | In-process `BUSY_UNTIL` estimate (`1.5 + 0.075*len`) plus `player_busy()` = HA state `playing` (quips only; errors count as free) | Mac `time.time()` |
| Explore talk on arm moves and Explore end | `pi/explore_talk.py` `Talker`, called from `pi/explore_arms.py` (via `pi/explorer.py`) | `ha_busy()` = HA state `playing` or `buffering`; errors count as free | Pi |
| Flight watch (ADS-B announcements) | `pi/flight_watch.py` | Own `busy_until` estimate plus `speaker_busy()` | Pi |
| Assist replies (and spoken shutdown confirmation) | HA Assist pipeline -> `mac/brain_v2.py` :8775 -> HA TTS on the Pi voice satellite | none; HA plays it | HA |

Other facts the design depends on:

- `pi/safety.py` `snapshot()` (`GET /state`) has `state`, `mode`, `run_s_left`, `last_trip_reason`, heartbeat fields, `arms`. It has **no mode-session ID, no mode start time, no event sequence, and no timestamp**. `last_person` is always `None`.
- Explore arm/talk events (`start`, `obstacle`, floor edge, `strut`, `end`) exist only inside the Pi explorer process and its log (`~/safety/explorer.log`). There is no read-only endpoint for them.
- Sentry recognition results exist only inside `mac/sentry.py` and in `sentry.log` lines such as `greet <name> (score ...)`, which contain names.
- STOP (`script.meccanoid_stop` / `meccanoid_say_stop`, built by `ha/settings_setup.py`) posts Pi `/stop`, then the brain. **It does not stop audio.** Speech already playing continues after STOP.
- The Pi already trusts the Mac wall clock to within `HB_TS_SKEW_S` = 2.0 s (`pi/safety.py`, heartbeat `ts` from `mac/hb_sender.py`), so Pi/Mac NTP agreement within about 2 s is an existing operational assumption.
- Rule in force (AGENTS.md/Stacey): no Mac-to-HA runtime calls except the existing `say()` and the read-only player check.
- Phase 1 `social_core/events.py` has `at`, `kind`, `source`, `event_id`, `data`; `person_seen` requires a `name` field. There is no producer-session or sequence field yet.

### Conflicts

1. **New Mac-to-HA reads.** Boundary 1 lists "Assist listening/conversation indications" and the speech model needs speaker state. On the Mac both mean polling HA states (`assist_satellite`/player entities) from a new process. That is outside the current Mac-to-HA rule. The ADR must either drop those signals for Phase 2 or explicitly ask Stacey to widen the rule (read-only GET of named entities, from the shadow only).
2. **Mode-session ID does not exist.** Boundaries 3 and 5 require an "authoritative mode-session ID". `GET /state` has none. Adding one changes `motion-safety`, a safety-critical area that needs Stacey's per-change approval. The shadow should derive a session locally instead (see R2).
3. **Producer adapters for Explore and Sentry cannot be read-only today.** Getting Explore events onto the Mac needs either SSH log tailing at runtime (not an approved runtime path) or a change to the Pi explorer (navigation process, safety-critical area). Sentry recognition needs either a change to `mac/sentry.py` or parsing `sentry.log`, which contains names. The ADR's "remain absent rather than guessed" rule is correct; the ADR should state plainly that for Stage B **only `/state` and Mac-local logs are available**, so Explore and Assist will be `unknown`.
4. **Names vs. privacy.** Boundary 7 says avoid names; Phase 1's `person_seen` schema requires `name`. Pick one: an ephemeral per-run person token in the shadow, with the name mapped only in memory.
5. **Producer list is incomplete.** `pi/flight_watch.py` and Sentry roast/explore jokes are speakers too. Any "would speak vs. did speak" comparison that ignores them will misread busy/overlap cases.

### Missing dependencies

- A read-only source of truth for "what was actually spoken" on the Mac. Today only Sentry's own lines are visible on the Mac; Explore talk and flight-watch lines are in Pi logs; Assist replies are in HA. Stage B's "compare logs with observed live behavior" needs a defined comparison source, or it should be limited to Sentry-originated speech.
- A stated clock-offset source and bound per remote input (only `/state` in Stage B, which has no timestamp, so receive time on the Mac monotonic clock is the observation time).
- A decision on where the shadow runs: a separate process (recommended), not inside `sentry.py`, `brain_v2.py`, or `hb_sender.py`.
- Phase 1 schema additions (`producer_session`, `seq`, `mode_session`, person token) as a Stage A ticket item, since the ADR's provenance rules cannot be tested without them.
- ADR index: `docs/decisions/README.md` did not list 0002 (fixed in `5558555`).

### Reliability concerns

- **Load on the live loop.** Sentry already polls `/state` at about 1 Hz and `state_pub.py` every 2 s; the Mac already runs Ollama quips and depth. A third poller must be low rate (≤ 1 Hz), short timeouts (≤ 1 s), `nice`d, and must never share a process with `hb_sender.py` (a stall there trips the heartbeat at 5 s).
- **Busy checks disagree.** Three busy implementations treat `buffering` and errors differently, and all fail open ("error counts as free"). The ADR's "unknown suppresses" is the opposite convention. That is fine for a shadow, but the trace will show many "would suppress" cases that the live robot actually spoke; document that as expected, not a policy failure.
- **STOP semantics.** Phase 1 holds all speech after STOP; live STOP does not stop audio at all. Shadow traces will diverge from reality on every STOP. Record STOP as observed from `/state` (`state`/`last_trip_reason` change), with the 1–2 s polling latency noted.
- **Polling cannot see short modes or quick STOP/restart.** A mode change and back between polls looks like no change. The local session counter should also bump on `run_s_left` increasing.
- **Log growth/retention** on the Mac: give concrete caps (for example 7 days or 20 MB, rotated) and a single env flag off switch.

### Reuse opportunities

- `GET /state` polling pattern and `active()` from `mac/sentry.py` for mode/STOP observation; no new Pi endpoint.
- `hb_sender.py`'s `boot` + `seq` pattern for `producer_session` + `seq` provenance and replay rejection.
- `pi/explore_talk.py` `Talker(speak=..., busy=...)` and Phase 1's `Speaker` protocol are the right seams for the later live gate (Stage C): a Social Core speaker adapter can wrap the same `tts.speak` call and player state.
- Existing logs (`sentry.log`, and copies of `explorer.log` pulled manually by the Grok Bot assistant) as **offline Stage A fixtures**, scrubbed of names, instead of building live adapters first.
- The 2 s heartbeat skew bound as the documented cross-host clock assumption.

### Recommended changes (priority order)

- **R1.** State the Mac-to-HA rule conflict explicitly. Phase 2 Stage B uses no HA reads unless Stacey approves a named, read-only exception. Without it, Assist/listening and speaker state are `unknown`.
- **R2.** Replace "authoritative mode-session ID" with a shadow-local session counter derived from `/state` transitions (`mode`/`state` change, or `run_s_left` increasing). No `motion-safety` change in Phase 2.
- **R3.** Limit Stage B inputs to `GET /state` on the Pi plus Mac-local Sentry logs, and say that Explore talk, flight-watch, and Assist are unobserved. Any Pi or Sentry code change to emit events is a separate, approved ticket (Explore = safety-critical area).
- **R4.** Add `pi/flight_watch.py` and Sentry roast/explore jokes to the producer inventory (table above).
- **R5.** Resolve names: shadow logs use a per-run person token; change or wrap Phase 1 `person_seen.name` accordingly.
- **R6.** Run the shadow as its own manually started process, ≤ 1 Hz polling, ≤ 1 s timeouts, `nice`, no LaunchAgent, never inside `hb_sender.py`/`brain_v2.py`/`sentry.py`.
- **R7.** Use Mac monotonic receive time as the observation time for `/state`; treat Pi/Mac wall clock as agreeing within 2 s (existing heartbeat bound) for diagnostics only.
- **R8.** Define the Stage B comparison source (Sentry log only, unless Stacey approves reading the Pi logs after the run).
- **R9.** Note that live STOP does not cut audio today, so shadow traces will diverge on STOP; keep the "should STOP silence conversation" question for Stage C.
- **R10.** Add ADR 0002 to `docs/decisions/README.md`; give concrete log caps and the off switch name.

### Open questions (answered by Stacey's decisions; remaining items deferred to Stage C in the ADR)

- **Stacey:** allow the shadow a read-only HA exception (player state and Assist satellite state), or keep Phase 2 to `/state` and Mac logs only?
- **Stacey:** is a later `motion-safety` `/state` addition (mode start time or session ID, read-only field) worth a per-change approval, or should the shadow derive it forever?
- **ChatGPT:** should Phase 1's event schema grow `producer_session`/`seq`/person token in Stage A, or should the shadow wrap events before Phase 1 parsing?
- **ChatGPT:** with Explore and Assist mostly unobserved in Stage B, is the shadow trace still the evidence you want, or should Stage A fixtures from scrubbed logs carry most of the evaluation?
