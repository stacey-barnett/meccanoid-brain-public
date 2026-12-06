# Post-reliability run assessment

Analyzed December 1, 2026 using retained local logs after the November 24, 6:23 PM CT reliability deployment. Both Mac and Pi deployment markers identify `8e399a9`. The analysis window starts at 18:23:36 local time. Explorer, Dell, and Sentry records with operating sessions end on November 24. The Pi safety and Mac Brain logs extend to December 1. The overlapping times and the deployment records support attributing the November 24 sessions to the reliability rollout. They do not establish that the same settings held continuously. [Deployment log](../../CHANGELOG.md#reliability)

## Observed results

| Evidence | Post-rollout observations |
|---|---|
| Sessions and settings | Five bounded Explore runs from 19:20:58 to 19:31:13 CT and three Sentry runs ending at 19:47:05 CT. Five Mac Explore watchers overlap the Pi runs. No retained Roast run was found in this window. Explore starts logged base PWM 255, steer 30, a 0.5 s max turn, wood preference, and corridor and stall detection on. PWM is a command value. |
| Avoidance and recovery | 46 arc starts, including 25 camera, 20 floor, and one sonar. Six adjacent arcs reversed direction within two seconds. Four consecutive avoidance pairs were at most eight seconds apart within a session. The log has no obstacle IDs. Sixteen recovery attempts produced five forward-progress reports without verified recovery and no fully verified recovery report. Three Explore exits cited the recovery limit and two cited motion-safety or control availability. |
| Recovery evidence | Of 29 logged phase outcomes, four reported observed motion, four stationary under command, one an unconfirmed command, and 20 unverified. The supplemental evidence includes 92 unknown samples and eight unconfirmed-command samples. These counters describe firmware commands and the camera estimator. They cannot establish stall cause or physical clearance. |
| Dell timing and motion | In 904 adjacent samples bounded by Explore sessions, median spacing was 0.32 s, p95 0.43 s, and maximum 1.92 s. Five intervals exceeded 1 s, all with forward commands at both endpoints. For logged motion receipt age, median was 0.092 s, p95 0.156 s, and maximum 0.703 s. Among 909 unique retained motion samples, 383 were unknown, 273 translation, 225 stationary, and 28 turning. These are receipt-age and publication-spacing observations. Exact age at each Pi decision and physical accuracy remain unknown. |
| Sonar | Of 911 retained Explore floor rows, 731 showed missing range or no valid echo. There were 180 usable front-range samples, with a median of 69 cm. The lack of an echo may reflect open space, geometry, or sensor behavior. It does not establish a failed sensor. Rear and side clearance were unavailable. |
| Arms and motion safety | Nine arm-job outcomes were logged, seven automatic and two manual. Five acknowledged their commands and five logged acknowledged cleanup. Those rows do not measure joint positions. The safety capture shows six STOPs, six heartbeat warnings, one heartbeat trip, and no matched serial fault in this window. The two Explore control-related exits cannot be reconciled to a specific transport failure from these records. |
| Recognition and speech | 97 face diagnostics, including 20 with a face present. For the face-present samples, median recognition score was 0.671, median box width about 9.8% of the frame, and median height about 17.4%. Frame receipt age had a 30 ms median and 143 ms p95. Four of six tracked greeting requests were admitted, with the other two attributed to cooldown and initiative budget. Admission alone does not confirm playback or recognition correctness. |
| Assist retries and gain | Brain records include 17 reply routes, with no Assist retry record in that source. A later Assist trace was unavailable. The Pi audio journal provided no matching records for the window. Playback gain, the active sink during the runs, and the effect of the retry guard therefore remain unknown. |

The records show repeat avoidance, bounded recovery exhaustion, and unverified maneuvers after deployment. They leave room contact, compact-arm clearance, physical stopping time, audibility, and recognition accuracy unconfirmed. Later Brain and safety records alone cannot establish later Explore or Sentry runs.

## Next navigation work

**First implementation candidate.** Add a bounded, local recovery evidence trace and extend the replay to classify each attempt from the same records. Carry an opaque session and attempt ID, monotonic timing, requested and acknowledged wheel commands where available, Dell sample identity and age, motion evidence and reason, sonar validity and age, arm interlock state, cause, and termination. Use the existing diagnostic paths and queues. The current mixed logs cannot tell whether the observed exhaustion was mainly sensing loss, a stationary chassis, or a command delivery problem.

Acceptance for this candidate:

1. Replay all five bounded November 24 sessions. Preserve the 16 attempts and five progress-only reports as historical aggregates. Flag missing records rather than filling them in.
2. Cover synthetic cases for stale or duplicate Dell evidence, fresh but unknown visual motion, unavailable or conflicting sonar, unknown wheel acknowledgement, independently observed movement, and a crossed STOP or mode boundary. Expected classifications distinguish attempted maneuver, acknowledgement, progress only, verified recovery, and unknown.
3. Confirm the diagnostic path keeps publication ahead of diagnostic work and uses bounded buffering. Exercise dropped records and slow output. The candidate leaves recovery, steering, speed, and STOP decisions outside the diagnostic path.
4. Make per-attempt accounting reproducible from local inputs. The report contains aggregate counts, missingness, and thresholds used for analysis. Keep names, raw frames, local paths, recordings, and credentials out of published artifacts.

| Priority after the evidence trace | Technical recommendation and gate |
|---|---|
| Repeated obstacles and recovery | Compare near-adjacent avoidance and recovery sequences with controlled, labeled replays. Only then evaluate whether the same obstruction is being revisited and whether a different bounded recovery helps. Require fewer repeat attempts with no extra false clearance or stale-cue acceptance in the same replay. |
| Arm and chassis clearance | Measure rest and compact gesture width, forward reach, and a sampled sweep envelope on both turn sides. Preserve pose and datum. Require an envelope and uncertainty margin before reasoning about passability. Separately approve any powered motion needed to verify it. |
| Sonar reliability | Separate absent samples, no echo, valid long readings, and mixed-indication runs. Compare front and rear evidence to known targets and verify coverage for angled obstacles. Require coverage and miss-rate evidence before considering sonar threshold changes. |
| Camera confidence and freshness | Include source receipt age and age at the Pi read, sample identity, motion quality, and missing-reason counts. Compare actual delays and unknown rates with the existing freshness limits before tuning. |
| Adaptive speed | Require independent motion and safe stopping-distance measurements under owner-approved conditions. Prototype speed policy in replay using acknowledged commands, observed translation, known clearance, and explicit fallback for stale or unknown inputs. The current PWM values are insufficient for deciding a safe speed. |

[Physical profile](../devices/pi5.md#physical-profile) · [Intelligent Exploration inputs](../devices/cameras.md#intelligent-exploration) · [Approval rules](../../AGENTS.md#non-negotiable-physical-safety)

## Reproduce with local captures

Run from the repository root. Omit optional sources that are unavailable. Provide the existing Pi log copies and Mac log paths locally.

```bash
python3 scripts/analyze_runs.py --since 2026-11-24T18:23:36 \
  --explorer /local/capture/explorer.log --safety /local/capture/safety.log \
  --floor /local/capture/dell_floor.jsonl --depth /local/capture/depth.log \
  --sentry /local/capture/sentry.log --brain /local/capture/brain_v2.log \
  --mac-marker /local/capture/mac.deployed --pi-marker /local/capture/pi.deployed
```

Use `--format json` for comparison or `--assist` and `--audio` with matching local captures. `--settings` accepts an allowlisted local JSON snapshot. The analyzer reuses the existing navigation cadence logic. It accepts separate source time zones and defaults to America/Chicago. The 1.0 s floor interval and 0.9 s motion receipt-age cutoffs serve different purposes. The analyzer performs local file reads and emits aggregate summaries. [Historical navigation assessment](navigation-perception-2026-11-23.md)
