# Social Core Phase 2, Stage B draft

Stage B evaluates hypothetical greetings alongside Sentry’s logged greeting attempts. The observer implements the Sentry-trial amendment to [ADR 0002](../decisions/0002-social-core-shadow-mode.md), merged in PR #63 at `a6c2fb8`. The draft was validated with synthetic logs and mocked HTTP.

## Inputs and assumptions

- The observer allows Pi `GET /state` and exactly two HA reads, `GET /api/states/media_player.barnett_pi5_voice_media_player` and `GET /api/states/assist_satellite.barnett_pi5_voice_assist_satellite`. Each endpoint is polled at most once per second, with a one-second response deadline and five-second backoff after three failures. Each failed, unavailable, stale, or unrecognized reading becomes unknown for that cycle.
- The satellite reports active conversation while listening, processing, or responding. Responding and player playback or buffering count as busy. Speaker state is idle only with a fresh idle satellite and a fresh player state of idle, paused, off, or standby. A positive busy signal can still block speech when the other entity is unknown. HA state-change timestamps can stay old while the entity is idle. A fresh API response cannot expose a device that has stopped updating while HA still reports it as available.
- The observer expects a complete, promptly flushed `seen <name|unknown> faces=<n> cos_sim=<score|None> obs_age_max_s=<seconds>` line before any associated `greet` line. Only recognition enters the policy. SFace cosine similarity for the largest face ranks matches. The recognizer accepts a name after applying both its 0.45 threshold and 0.06 runner-up margin. The observer preserves that decision. A fresh unknown face is eligible only for a generic hypothetical greeting. Cosine similarity and raw names stay out of the trace.
- The tail starts at EOF and skips existing content after rotation or truncation. The observer adds the elapsed monotonic time from the previous scan start through evaluation to `obs_age_max_s`. A partial line keeps the earlier scan as its reference. This bounds time in the tail after append under the prompt local-write assumption. Delays before append are not measurable here. The trace keeps the producer estimate, tail delay, and receipt time separate. Missing or malformed ages and read gaps cannot produce a greeting. The cutoff remains two seconds.

The producer’s `obs_age_max_s` adds an estimated 1.5 seconds to the measured duration through `look()`. The estimate combines a one-second age check from Mac MJPEG receipt with a half-second transport allowance. Neither measures camera exposure. The snapshot fallback’s request time is included in `look()`. The Pi normally selects a frame using its ingestion time, and the log line carries neither the camera path nor a capture timestamp. A wall-clock step can affect the producer’s MJPEG or snapshot age checks. The observer treats log wall times as advisory and rejects long monotonic read gaps. Treat capture timing around a known clock step or suspend as inconclusive.

The local tail targets a scan every 250 ms. Pi and HA requests continue on their own schedule at up to 1 Hz each, and a pending request does not block the local scan. The shadow uses the last fresh state while a new read is pending. A failed or expired read becomes unknown before the next policy evaluation. With the estimated camera allowance, a 100 ms recognition and a 250 ms tail interval give an age estimate of 1.85 seconds. Longer recognition, delayed log reads, and partial lines can still exceed the two-second cutoff. Measure the actual stale rate in the first approved trial.

## Run and stop after owner approval

Run from the repository checkout on the Mac with Python 3.9 or newer. The separately authorized Sentry instrumentation requires `SENTRY_SHADOW_LOG=1`. Use the existing local `ha_pub.env`. The observer reads `HA_PUB_TOKEN` from that file and sends it only to the approved GET paths on the configured HA origin. It bypasses proxies and refuses redirects. The credential stays out of trace and console output.

```sh
SOCIAL_SHADOW=1 nice -n 10 python3 -m social_core.shadow_live --minutes 15
```

The run ends at the selected limit, up to 60 minutes. Ctrl-C ends the run and prints the summary. The process also emits anonymized JSON Lines to `~/meccanoid-brain-v2/social_shadow/`, with a five MB file cap, four files total, and seven-day retention enforced when the command starts. `--state-url`, `--sentry-log`, `--ha-env`, `--out`, and `--personality` select the input paths and run settings. The 256-event ingress cap and ten-minute policy history are inherited from Stage A. The tail also discards a read on a burst exceeding its bounded intake and reports the gap.

The console shows a decision for each recognition when its ten-second comparison window closes. A comparison uses the anonymous identity, log order, provisional mode session, and receipt-time window. Overlapping matches, unknown-face attempts, log gaps, and incomplete windows can make a comparison ambiguous. Losing a Pi mode sample invalidates open comparisons for that session, even when a greeting attempt was already matched.

A matching attempt and a busy HA speaker sample at recognition also make a comparison ambiguous. Sentry may already have affected the speaker state before the observer evaluated the recognition. The report preserves the hypothetical policy decision and treats the greeting line as evidence of a call attempt and its result. It makes no playback claim and assigns no reason to an absent attempt. The summary’s speech counts include repeated deferrals and later decisions for a request. Comparison counts include one row per recognition and additional rows for unmatched attempts. Assist replies, Explore talk, and flight watch have unknown coverage in this Sentry trial.

## First trial checks

After separate trial approval, check the stale rate and whether the media player reports Sentry TTS playback. The amended ADR verified satellite state changes during Assist. Sentry announcement visibility remains unverified.

The manual observer has no deployment entry. Rollback for an approved trial is to stop the process and revert the observer commit if it was integrated. The local trace files can be removed independently.

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p 'test_social*.py'
```

## Trial procedure (needs Stacey's separate go)

Trial 1 results: [docs/trials/social-core-stage-b-trial-1.md](../trials/social-core-stage-b-trial-1.md). Follow-ups: [proposal](../proposals/social-core-stage-b-followups.md).

`sentry.py` never drives, and motion-safety drops nonzero drive in sentry mode. The only physical action is an arm gesture via `POST /arm`, which runs when the dashboard toggle **Arm gestures (sentry + roast)** is on at mode start. `SENTRY_GESTURES=0` only sets the fallback used when that HA read fails, so it is not a guard.

**Pre-flight (all required)**
1. The shared actuator power rail is physically off, and Pi `/state` shows `servos: "00000"`.
2. Stacey confirms the Arm gestures toggle is OFF on the dashboard.
3. `/state` shows `SAFE_IDLE`, `mode: idle`, `armed: false`, `drive_sent [0,0]` and `hb_warn: false`.

**Run**
1. On the Mac, start the observer in the foreground of tmux so Ctrl-C works and the summary prints:
   `tmux new -s shadow 'cd ~/src/meccanoid-brain-trial && SOCIAL_SHADOW=1 nice -n 10 python3 -m social_core.shadow_live --minutes 12'`
   Use a separate `main` worktree, never Codex's checkout.
2. Stacey starts sentry mode within a minute. The dashboard run stops itself after 10 minutes. The 12-minute observer covers that, plus about a minute of idle at the end.
3. A monitor polls `/state` every 5 s. It POSTs `/stop` and aborts if drive is nonzero, servos are not `00000`, `hb_warn` is true, or the mode is unexpected.
4. **Abort on any gesture attempt:** if a `gesture` line appears in `sentry.log`, press STOP and end the observer.

**End:** when the observer prints its summary (or press Ctrl-C in tmux), press STOP and confirm `SAFE_IDLE`/idle/unarmed/drive [0,0]. Do not use `kill -INT` on a backgrounded job; it is ignored.

**Afterwards:** read the summary and `social_shadow/trace.jsonl`. Report unique recognitions separately from policy updates, list `gesture` lines (expect none), and grep the trace for names (expect none).

**Turn the logging off:** delete `~/meccanoid-brain-v2/sentry.env`, or set the flag to `0`, then `launchctl kickstart -k gui/$(id -u)/com.barnettlabs.meccanoid-sentry`.
