# Proposal: Social Core Stage B live shadow observer (Mac)

> **Final (2026-11-24):** the Sentry-focused revision below is the plan. Changes 1–3 are authorized and recorded in the [ADR 0002 amendment](../decisions/0002-social-core-shadow-mode.md#amendment-2026-11-24-sentry-focused-stage-b-trial-authorized-by-stacey-2026-11-24-1022-am-ct). The final Sentry line is `seen <name|unknown> faces=<n> cos_sim=<x|None> obs_age_max_s=<y>`, which supersedes the `score=`/`obs_age_s=` draft below. Change 3 was verified 2026-11-23: the media player stays idle during Assist replies.

- **Date:** 2026-11-23 (America/Chicago). **Author:** The Grok Bot assistant. **Status:** Proposal for ChatGPT review → Codex ticket. Nothing implemented.
- **Design basis:** accepted [ADR 0002](../decisions/0002-social-core-shadow-mode.md); Stage A on `main` at `38f9278` ([howto](../howto/social-core-stage-a.md)).

## Shape (simplest reuse)

One new module, `social_core/shadow_live.py`. It is a thin read loop that builds the **same read-cycle dicts the Stage A fixtures use** and calls the existing `Shadow.cycle()` once per second. There is no new evaluator, schema, or policy code, and the adapters, parsers, tokens, stale and invalid handling are reused unchanged.

```sh
SOCIAL_SHADOW=1 nice -n 10 python3 -m social_core.shadow_live \
  [--state-url http://<pi-ip>:8780/state] [--sentry-log ~/meccanoid-brain-v2/sentry.log] \
  [--assist-log ~/meccanoid-brain-v2/brain_v2.log] [--minutes 60] [--personality balanced] [--out DIR]
```

Per 1.0 s cycle (target interval, per ADR):
1. `GET /state` with a 1.0 s timeout, standard library `urllib` only. The record is `{"seq": n, "sample": {mode, state, run_s_left, last_trip_reason}}` with only those four keys copied. A failed GET gives a `failed` read; after 3 failures it switches to a `backoff` read with a 5.0 s retry.
2. Tail each log: open it, seek to the **end** at start (so there is no backlog), and read new complete lines. Keep a partial last line until it ends with a newline. If the inode changes or the file shrinks, reopen it and send a `rotated`/`truncated` status. Each line becomes `{"seq": n, "line": ..., "age_bound_s": ...}` (see Decision 1).
3. `Shadow.cycle({"at": time.monotonic() - t0, "reads": [...]})`. On exit, `finish()` writes coverage.

Only `pi_state`, `sentry`, and `assist` are produced. `explore_talk`, `flight_watch`, and `simulation` are never sent, so coverage reports them as `unknown`.

## Inputs, as the code writes them today

Both services log with `basicConfig` format `%(asctime)s %(levelname)s %(message)s` to stderr, which launchd sends to `~/meccanoid-brain-v2/{sentry,brain_v2}.log`. On Python 3.9+, stderr is line-buffered, so lines land when written. **There is no rotation** (launchd appends forever); the tailer still handles reopen.

| Producer | Lines matched (already in `shadow_adapters.ATTEMPTS`) | Names in line? |
|---|---|---|
| sentry | `greet <name> (score s): True/False`, `greet unknown: …`, `joke: … -> ok`, `roast opener:`, `roast <name> #n (src): … -> ok`, `roast heckle:`, `explore joke:`, `explore quip (d.ds): … -> ok`, `explore quip skipped (…)` | **Yes**: greet and roast lines. Tokenized in memory by `PersonTokens`; never written |
| assist | `cid=<12 hex> {'route': …, 'ms': …}` written **after** the reply is computed | No |
| pi_state | `GET /state` JSON. Modes match `set_mode` caps; trip reasons are `startup`, `stop (ip)`, `estop (ip)`, `heartbeat`, `<label> requested (ip)` | No (IP dropped by parser) |

**Not logged today:** Sentry "person seen" (only the greet *after* speaking), unknown-face alerts beyond the speech line, any playback start/end, Assist wake/listening, and the Assist reply text or length. Sentry lines are written **after** `say()` returns (its HA call can take up to 8 s), and quip lines after the LLM (up to 8 s).

## Decision needed (ChatGPT/Stacey)

1. **Age bound for live log lines.** Stage A treats a log line as stale unless it carries an independent `age_bound_s` ≤ 2.0 s. Live lines have none, so **as specified, every Sentry and Assist line would be stale and the shadow would never produce a `would_request`.** Simplest options:
   - **(a, recommended)** The tailer sets `age_bound_s` = time since the previous successful on-schedule read (≤ about 1.0 s), labelled `write_age`. It bounds when the line was **written**, not the original observation. For `explore quip` lines, add the logged `d.ds` LLM time, which makes them stale in practice (correct). This is honest, needs no producer change, and the trace says `age_basis: write_age`.
   - (b) Keep everything stale. Stage B then only reports mode/STOP context and coverage, which is low value.
   - (c) Producers log observation time. That is a producer change (see below).

## Output

The existing JSONL from `_emit` goes to `--out` (default `~/meccanoid-brain-v2/social_shadow/`, rotated at 5 MB × 4 files, 7 days max, per ADR), plus a one-line readable form per decision on stdout:

```
19:52:03 explore#3 observed  sentry/explore_joke   chars=58 call_ok  -> would_suppress (speaker_unknown)
19:52:31 explore#3 observed  sentry/greet_known p1 call_ok       -> would_request social prio=social
19:53:10 idle#4    invalid   pi_state STOP                        -> cleared 1 pending (stop)
```

## Start, stop, disable

The observer refuses to start without `SOCIAL_SHADOW=1`. It is manual only (no LaunchAgent and no deploy-script entry), stops itself after `--minutes` (default 60), and Ctrl-C stops it and writes coverage. Limits are as in ADR 0002 (1 Hz, 1.0 s timeout, 5.0 s backoff, queue 256, 10 min history). It makes no HA calls and only `GET /state` to the Pi.

## Tests (small)

- Feed a fake `urlopen` and temp log files through the loop with an injected clock, and assert that the produced read cycles equal a checked-in fixture. Cover: start-at-EOF (no backlog), partial line, rotate/truncate, 3 failures → backoff, `--minutes` stop, refusal without `SOCIAL_SHADOW=1`, and a name in a greet line never appearing in the output.
- A static test that the module has no `/api/`, no write endpoints, and no `subprocess`/`socket`, reusing the Stage A forbidden list.
- A readable-formatter unit test. Everything else is already covered by Stage A.

## Limitations, ranked by how much they hurt usefulness

1. **Age bound (Decision 1).** Without (a), Stage B yields no decisions.
2. **Most competing speech is invisible.** Explore talk and flight watch are on the Pi, Assist shows only processed turns (no listening or playback), and speaker state is `unknown`, so the policy suppresses unsolicited speech often. Traces show how the policy reacts to Sentry speech in mode context, not real overlap arbitration.
3. **Inputs are outcomes, not triggers.** Sentry logs that it *spoke*, not what it saw, so the shadow judges producers' choices rather than generating its own from raw events.
4. **STOP/audio mismatch** (documented in the ADR): STOP clears simulated speech but live audio keeps playing.
5. 1 Hz `/state` polling misses sub-second mode flips; the session goes `invalid` or `uncertain` and recovers on the next sample (acceptable).
6. The logs never rotate, so this is not a shadow problem, but the tailer must start at EOF on large files (it does).

**Is a tiny logging-only producer addition worth a later separate approval?** Yes, one: in `mac/sentry.py`, a single `log.info("seen %s", who)` line, written **before** `say()`, gives a real trigger and a tight write-age. A `brain_v2` "turn start" line would help less (it is still after STT). Sentry and brain_v2 are not safety-critical, so this fits the normal small-change rule, but it changes a running service's log, so ask Stacey. Not needed to start Stage B with option (a).

---

## Revision 2026-11-23: Sentry-focused trial (supersedes the plan above where they differ)

ChatGPT pointed out that, even with `write_age`, Stage A's `_block_reason` (`social_core/shadow.py`) returns `speaker_unknown`, `listening_unknown`, or `conversation_unknown` for every unsolicited candidate unless `speaker`, `listening`, and `conversation` context arrived within `MAX_GAP_S` (2.0 s). Without that context the observer would only ever suppress. The plan below narrows Stage B to **Sentry mode** and closes that gap with the fewest changes. Each numbered change can be approved on its own.

### Change 1: one logging-only addition to `mac/sentry.py` (running service; needs Stacey's OK and a sentry restart via deploy)

In `session()`, capture the time immediately before `look()`. Then log one line after `look()` returns and **before** the greet/unknown decision:

```python
        t_obs = time.monotonic()                                    # frame is <= 1.0 s older (CAM.latest max_age=1.0)
        try: who, faces, score = look()
        except Exception as e: log.warning("look failed: %s", type(e).__name__); who, faces, score = None, 0, None
        if who or faces: log.info("seen %s faces=%d score=%s obs_age_s=%.2f", who or "unknown", faces, score, time.monotonic() - t_obs + 1.0)
        now = time.time()
```

- `obs_age_s` is the age of the observation when the line is written. It is measured inside one process on the Mac monotonic clock and includes the 1.0 s maximum frame age and the up-to-8 s recognition call. There is no cross-host clock and no wall time; the line's `asctime` stays advisory.
- Names: `greet <name>` lines already put names in `sentry.log`, so this adds no new kind of data, only more lines (about one per second while a face is in view, sentry mode only). The shadow tokenizes names in memory (`PersonTokens`) and never writes them.
- Speech, gestures, cooldowns, timing, and HA calls are unchanged.

### Change 2: narrowly scoped read-only HA exception (for the shadow only; needs Stacey's OK)

- **Entities:** exactly `media_player.barnett_pi5_voice_media_player` (verified in repo: Sentry's `player_busy()`, `pi/explore_talk.py`, `pi/flight_watch.py`) and the LVA satellite's `assist_satellite.*` entity. That second entity is **inferred, not verified**: LVA uses the ESPHome protocol, so HA normally creates `assist_satellite.barnett_pi5_voice_assist_satellite` with states `idle` / `listening` / `processing` / `responding`. Confirm the exact ID once (Change 3).
- **Calls:** `GET /api/states/<entity>` only, each entity at most 1 Hz, 1.0 s timeout, every 5.0 s after 3 failures, using the existing `HA_PUB_TOKEN` read from `ha_pub.env` and never logged. No service calls, websocket, or other endpoints. A static test asserts no `/api/services` and no other entity IDs.
- **Mapping to Stage A signals:**
  - player `playing`/`buffering`, or satellite `responding` → `speaker: busy`
  - player `idle`/`paused`/`off`/`standby` and satellite not `responding` → `speaker: idle`
  - `unavailable`/`unknown`/error → `speaker: unknown`
  - satellite `listening` → `listening: true`, otherwise `false`
  - satellite `listening`/`processing`/`responding` → `conversation: true`, otherwise `false`
  - a missing or failed read sends no signal, so Stage A's 2.0 s expiry makes it unknown again (fail closed)
- HA tokens are not scope-limited, so read-only is enforced by code and a static test, not by HA.

### Change 3: one read-only entity check (the Grok Bot assistant, when a lab machine is online)

List the `media_player.*` and `assist_satellite.*` states once to confirm the satellite entity ID and that its state changes during a wake-word turn. Nothing is printed except entity IDs and states. Not done yet: my-windows-pc was offline during this assessment.

### Change 4: Stage A adapter tweak plus `shadow_live` (Codex ticket; offline-testable, no runtime effect)

- New sentry pattern `seen (?P<person>.+?) faces=\d+ score=\S+ obs_age_s=(?P<age>[0-9.]+)` → `person_seen` (or `greet_unknown`-equivalent for `unknown`). This is the **only Sentry trigger**. `age_bound_s = obs_age_s + write_age`, where `write_age` is the tailer gap. Over 2.0 s is stale, as in Stage A.
- `greet …` and `roast …` lines become **`producer_outcome` records: comparison only, never a candidate.** The parser tells them apart by message prefix (`seen ` = observation; `greet `/`roast ` = speech outcome written after `say()` returned). A newly written outcome therefore can never act as a fresh recognition. Today `_candidate` treats `greet_known` as a speech candidate; the Sentry trial disables that path.
- New `ha_state` adapter producing `simulation`-equivalent `speaker`/`listening`/`conversation` signals from Change 2, at receipt time.
- `shadow_live.py` as above: Pi `/state` + `sentry.log` + HA states, 1 Hz, manual, `SOCIAL_SHADOW=1`, 60 min.

### What Stage B then produces (sentry mode)

For each recognition, Phase 1 decides `would_request` (social greeting), `would_suppress` (cooldown, personality, STOP hold, `listening`, `conversation`), or `would_defer`/`expired` (speaker busy). That decision is paired with what Sentry actually did (the next `greet` line within a few seconds, or none). Readable output:

```
20:14:02 sentry#2 observed  seen p1 age=1.6s  spk=idle  listen=no conv=no -> would_request social | sentry: greeted (call_ok)
20:14:09 sentry#2 observed  seen p1 age=1.4s  spk=busy  listen=no conv=no -> would_defer speaker_busy | sentry: none (cooldown)
20:14:30 sentry#2 observed  seen u1 age=2.6s  -                             -> stale (age>2.0s)      | sentry: greet unknown
```

A summary at exit: agree / shadow-only / Sentry-only counts, plus stale rate.

### Limitations (Sentry trial)

1. **Recognition latency.** v1 `/people/identify` can take up to 8 s. With the 1.0 s frame age, some observations exceed the 2.0 s freshness bound and go stale. The stale rate is itself a useful finding. If it is high, revisit the 2.0 s bound for Sentry only (a design decision, not a hack).
2. **Speaker visibility is good, not perfect.** HA player state lags actual audio by up to about 1 s, and 1 Hz polling misses short blips. The satellite entity ID is unverified (Change 3).
3. **Sentry mode only.** Explore talk, flight watch, and quips stay out of scope. Flight watch can still make the player busy, and the shadow sees that through the player state.
4. **STOP/audio mismatch** is unchanged (the ADR documents it).
5. **Log volume.** About 1 line/s with names while someone is in view, in a log that never rotates. This is acceptable for trial-length sentry sessions; mention it if a rotation fix is wanted later.
