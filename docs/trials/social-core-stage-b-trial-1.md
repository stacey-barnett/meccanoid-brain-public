# Social Core Stage B, trial 1 (2026-11-24, anonymized)

A stationary, read-only Sentry shadow trial. Stacey authorized it at 11:21 AM CT and ended it early at 11:33 AM CT. P1 is the one recognized person, and unknown faces get per-run tokens. No names appear in this file or in the trace.

**Verdict (ChatGPT review):** technically successful, with one procedural deviation (the gesture toggle was on) and an incomplete observer shutdown.

## Timeline (CT)

| Time | Event |
|---|---|
| 11:22:33 | Observer started (`main` at `cb06e58`, `--minutes 15`, default limits) |
| 11:23:27 | Sentry mode started from the dashboard, a 10-minute run |
| 11:24:11 to 11:33:24 | `seen` lines in `sentry.log` |
| 11:33:25 | Sentry run cap reached: state ACTIVE, mode idle |
| 11:34:01 | STOP: SAFE_IDLE, idle, unarmed, drive [0,0], hb ok, servos `00000` |

## Safety and the deviation

- A 5-second `/state` monitor showed drive [0,0], `dropped_drive` 0 and servos `00000` throughout, and `hb_warn` was never true. Nothing moved.
- **Deviation:** the dashboard Arm gestures toggle was ON. Sentry attempted 10 gestures (7 `wave`, 3 `hands`). motion-safety refused every one with `servos not all present (00000)`, so the servo-power interlock was the only thing blocking them.
- Expected side effects: 10 greetings, 9 jokes and 3 unknown-face phone alerts.

## Results

- **Recognition:** 97 `seen` lines (92 from P1, 5 unknown), always 1 face. 4 lines had cos_sim within ±0.06 of the 0.45 threshold.
- **Freshness:** producer `obs_age_max_s` was 1.57–1.74 s, and tail write age was 0.25–0.26 s. The shadow age bound was 1.82–1.99 s (median 1.85), so **0% stale**. The fixed 1.5 s camera allowance dominates, and margin to the 2.0 s cutoff fell as low as 0.01 s.
- **Policy updates (159):** would_request 7, would_suppress 89 (81 "person already present"), would_defer 63 (32 speaker busy), expired 1. These are repeated policy evaluations, not unique observations; see "Counts" below.
- **Sentry attempts:** 10 greeting calls (7 P1, 3 unknown), all `call_ok`.
- **Comparisons (97, one per recognition):** agree 68 (65 neither, 3 both), ambiguous 28, shadow_only 1.
  - Sentry greets P1 again every 30 s while P1 stays in view. The shadow treats that as "person already present" and skips it, which accounts for 3 extra Sentry greetings.
  - The shadow_only row is an unknown face inside Sentry's 30 s unknown cooldown. The shadow tokenizes each unknown sighting separately, so it has no shared unknown cooldown.
- **HA visibility:** this answers the open question: the media player reports `playing` during Sentry `tts.speak`. 104 busy samples had no conversation active. Assist `listening` showed up 7 times.
- **Limits held:** Pi `/state` was read 679 times at 1.005–1.040 s intervals, and HA 680 times combined (median 1.025 s). There were no failed polls, backoffs, overflows or invalid sessions.

## Counts

There is one comparison per recognition, plus one per unmatched Sentry attempt (none in this run). That gives 97 comparisons. The 159 policy updates include deferred requests being evaluated again on later cycles. Policy updates and unique recognitions are different measures and should be reported separately.

## Observer shutdown

The observer was started as `nohup … &` from a non-interactive shell, so it ignored SIGINT. It did not stop on `kill -INT` and was killed with SIGTERM. `shadow_live` writes its summary only on `KeyboardInterrupt` or when the time limit is reached, so this run has no summary record. The figures above were rebuilt from `trace.jsonl`.
