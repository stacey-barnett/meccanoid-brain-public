# Cameras (Meccanoid)
Updated 2026-11-24 (America/Chicago).

| Camera | Where | Found by | Service | Port | Job |
|---|---|---|---|---|---|
| Logitech C930e | Head, tilted up | `cams.head()` (`/dev/v4l/by-id/usb-*Logitech_Webcam_C930e*-video-index0`, fallback `/dev/video0`) | `meccanoid-cam` | 8770 | Faces, follow-me, sentry, head depth turn hint (`/hint`), motion check (`/motion`) |
| Dell WB3023 | Chest, low and near level, just above the battery | `cams.floor()` (`usb-*Dell_Webcam_WB3023*-video-index0`, fallback `/dev/video2`) | `meccanoid-cam-floor` (`CAM_ROLE=floor`, hand-installed unit) | 8771 | Floor words and obstacles for Explore (`/floor_hint` on the Mac) |

- Both stream 640x480 MJPEG. The Pi never decodes; it serves only whole JPEGs and skips the first frame after each wake.
- Dell snapshots kept on the Mac (`~/meccanoid-brain-v2/dell_floor/`) can show people; they stay on the Mac.
- Rollback to the head-cam floor check: tag `pre-dell-floor-2026-11-19` (see `/workspace/labs/DELL_FLOOR_FINAL_2026-11-19.md`).

The [November 2026 navigation evaluation](../evaluations/navigation-perception-2026-11-23.md) documents observed hint timing, historical floor and obstacle behavior, and a same-input depth comparison.
The [offline Dell freshness replay](../evaluations/dell-freshness-2026-11-23.md) compares publication order and diagnostic delays using local recordings and simulated failures.

## Dell geometry in Explore

The 640×480 camera is centered laterally, 22.225 cm above the floor, and pitched down 4°. Its lens is 3.81 cm behind both the front of the body and the leading edge of the wheels. The first visible floor was measured at 30.48 cm ahead of the lens. A symmetric pinhole image with square pixels gives an effective vertical field of view of 64.2° and a blind strip of about 26.7 cm ahead of the wheels. Projection assumes level ground and the nominal pitch during travel.

| Setting | Default | Role |
| --- | ---: | --- |
| `DELL_CAM_H_CM`, `DELL_PITCH_DEG`, `DELL_VFOV_DEG` | 22.225, 4, 64.2 | Ground projection and image horizon, about 44% down. These supersede the old fixed `DELL_HORIZON`. |
| `DELL_FRONT_SETBACK_CM`, `DELL_LATERAL_OFFSET_CM` | 3.81, 0 | Lens position relative to the front wheel edge and robot centerline. |
| `DELL_BODY_WIDTH_CM`, `DELL_WHEEL_TRACK_CM`, `DELL_WHEEL_OUTSIDE_CM` | 30.48, 10.795, 12.7 | Straight-ahead body footprint and the two wheel paths. |
| `DELL_PATH_MARGIN_CM` | 2 | Lateral allowance on each side of the body and each wheel patch. The projection covers the straight path. Turns can sweep wider. |
| `DELL_FAR_TOP`, `DELL_SPLIT` | 0.58, 0.77 | Approximate 126 cm and 49 cm ahead of the wheels. These keep the floor classifier's lookahead near its original intended distances. |
| `DELL_FLAT`, `DELL_GAP_ROWS`, `DELL_PCT` | 0.35, 3, 10 | Relative-depth gradient cutoff, run length and support for thin obstacles. The center cue includes obstacles across the projected body width. |
| `CAM_EARLY_CM`, `CAM_BACK_CM`, `CAM_SIDE_CM` | 80, 30, 45 | Existing Explorer arc, backup, and side-arc thresholds. New Dell ranges use the wheel edge as their origin. |

For measured wheel diameter, sonar mounting dimensions, arm span, and pending compact-envelope and turn-sweep checks, see the [robot physical profile](pi5.md#physical-profile).

Each zone's `range_state` is `edge` for a projected floor boundary, `occluded` when the floor ends at the bottom of a usable profile, `open` when the visible path has no detected edge, or `unknown` when there is insufficient floor evidence. `near_cm` is the estimated wheel-relative distance for an edge, the visibility bound (`blind_cm`) for occlusion, null when open, and absent when unknown. The bound can trigger the existing backup cue. The blind strip itself stays unobserved even in open views. These are provisional estimates from Depth Anything V2 Small's relative output.

The projected wheel patches reuse the household color, glare and texture rules on visible floor in the near band. An off-preference patch at the existing Explorer confidence cutoff of 0.6 can steer away from that wheel even while the broad vote reads as preferred. A nearby obstacle or wheel-edge cue can carry through a fresh frame that loses it, for up to `CAM_HOLD_S` (0.8 s) from the prior observation. The hold uses the hint age, resets for a new Explore session, and can be turned off with `CAM_HOLD_S=0`. Existing floor voting, far-side persistence, and sonar priority still apply.

Offline replay of 36 archived Dell Depth Anything maps changed the center cue counts from 9 arcs, 3 backups and 24 without a cue to 4 arcs, 5 backups and 27 without a cue. The underlying stills were diagnostic overlays without measured target distances or contact labels. The November logs showed carpet/near-wood disagreements and close Dell cues without a sonar return. The replay measures how cues change on those inputs. Timing still publishes before diagnostics, with the existing 1 s freshness budget on the Pi.

For a separately approved rollout, deploy the Mac depth files and Pi Explorer together through the normal deploy workflow. For rollback, restore the previous `dell_floor.py`, `floor_hint.py`, `depth_steer.py`, and `explorer.py` as a set from the timestamped backups, restore any settings changed for the rollout, and restart the Mac depth and Pi Explorer services through the approved rollback procedure. Motion-safety remains the final command authority, including STOP, ESTOP, heartbeat, and Nano sonar cutoffs. [Deployment](../howto/deploy-a-change.md) · [Rollback](../howto/rollback.md)

## Intelligent Exploration

The Mac depth service submits the already decoded Dell frame and visible-floor profile to a one-frame mailbox after publishing the floor hint. A separate OpenCV worker tracks spread-out floor features and fits their relative translation and yaw in the calibrated ground plane. The existing `/floor_hint` endpoint adds a `motion` field with its own age. It can report translation, turning, stationary, or unknown. Duplicate images, large gaps, short intervals, glare, poor texture, and inconsistent tracks can leave the result unknown. The estimator assumes a fixed camera, mostly level ground, and a majority of fixed visible features. It uses Mac JPEG receipt intervals and does not have exposure timestamps. A large moving object or camera vibration can still confound the estimate. The old head-camera `/motion` remains available for diagnostics and fallback configuration.

| Setting | Default | Role |
| --- | ---: | --- |
| `DELL_MOTION` | 1 | Enable the Mac observer. |
| `DELL_MOTION_LINEAR_CM_S`, `DELL_MOTION_YAW_DEG_S` | 4, 15 | Per-pair minimum directional rates for translation and yaw. |
| `INTELLIGENT_EXPLORE` | 1 | Use Dell motion, coordinated steering, and bounded recovery during Explore. Set to 0 for the previous Explorer policy. |
| `EXPLORE_COMMIT_S` | 0.65 | Hold the avoidance direction across conflicting ordinary cues. Urgent obstacles and floor cues can override immediately, including during the forward kick. |
| `EXPLORE_DELL_STALL_S` | 2.0 | Required observed stationary time under a matching drive command. `MOTION_STALL=0` disables the forward-stall trigger. |
| `EXPLORE_RECOVERY_ATTEMPTS`, `EXPLORE_PROGRESS_TIMEOUT_S` | 3, 7 | Bound attempts and allow this much forward command time to regain evidence of progress. Rests do not consume that time. |
| `EXPLORE_PROGRESS_S` | 0.6 | Minimum Dell-observed forward travel time without an active avoidance cue before resetting the attempt count. |

The Pi correlates unique Dell frame pairs with its existing drive and fresh sonar reports. Fresh Dell evidence takes priority. Before the first recovery, unavailable Dell evidence permits the existing 10-second fallback using steady, valid sonar echoes or usable head-camera comparisons under a matching forward command. That fallback triggers an unverified recovery, and unknown vision with no supporting evidence does not trigger a stall. A changing sonar echo can contradict stationary vision and gives context for a backup. Nano serial errors are logged locally, and the state API provides neither a fresh serial-health flag nor an acknowledgment timestamp. A matching `drive_sent` is therefore command evidence only. The Pi reports stationary under command as a possible stall, distinguishes unconfirmed commands or unavailable vision, and ends the Explore session on a motion-safety HTTP refusal or outage. It uses the existing normal idle mode when recovery is exhausted and suppresses automatic Explore reentry until it sees a mode change.

Recovery observes backup and yaw separately while respecting the current reverse and turn limits. It briefly checks late frame pairs with zero drive and can try the opposite turn if nearby cues permit. The Interaction Director can offer one recovery line and its existing arm gesture after both maneuver evidence and clear forward progress. Failed or unverified recoveries are logged locally. Normal STOP, ESTOP, heartbeat, sonar protections, and motion-safety authority remain in effect.

The November assessment found 24 quick opposing arc starts and nine apparent stalls during a serial write outage. Retained Dell overlays have sparse, annotated frames. Offline tests use projected ground motion and simulated drive, sonar, and transport reports. They exercise behavior without validating physical travel distances or turn rates.

After Stacey approves rollout, deploy the Mac depth files and Pi Explorer files together while idle. For rollback, `INTELLIGENT_EXPLORE=0` restores the previous Explorer policy, and `DELL_MOTION=0` disables the Mac observer. A code rollback restores the timestamped `depth_steer.py`, `explorer.py`, `explore_arms.py`, and `explore_talk.py` backups before restarting the Mac depth and Pi Explorer services. The two new modules are unused by the restored code. [Deployment](../howto/deploy-a-change.md) · [Rollback](../howto/rollback.md) · [Navigation assessment](../evaluations/navigation-perception-2026-11-23.md)

### Optional recovery evidence trace

This candidate adds a diagnostic-only Explorer observer. It defaults off. With separately approved `EXPLORE_RECOVERY_TRACE=1` in the Explorer process environment, it records local JSONL with 64 queued records and at most two 1 MiB files at `~/safety/recovery-evidence.jsonl` and `recovery-evidence.jsonl.1`. File writes and rotation run off the drive thread. Full queues drop records. Sequence gaps and drop counts let the replay identify incomplete attempts.

Copy the rotated and current files locally, in that order, and use `python3 scripts/replay_recovery_trace.py <older> <current>`. The replay preserves software-reported recovery outcomes separately from classification and flags gaps and session boundaries. It separates legacy wheel command samples from acknowledged commands when those fields exist. It reports sample age, duplicate or unknown motion evidence, sonar status, and arm travel interlock observations without identifying people or storing raw frames.

For the November 24 recordings, `--legacy-explorer <local-log> --since 2026-11-24T18:23:36` reproduces five Explore sessions, 16 recovery attempts, and five progress-only reports. Older data lacks the new linkage and stays aggregate-only. For review, compare a future authorized trace with the existing Explorer log and verify queue drops and source age under contention. The trace has no role in steering, speed, floor hint publication, or STOP. [Post-rollout analysis](../evaluations/post-reliability-runs-2026-12-01.md)

After approval, deploy the new module and Explorer together. To disable the observer, remove the opt-in in a separately approved maintenance window. For code rollback, restore the prior timestamped Explorer file through the normal workflow. Retain or remove diagnostic copies locally as appropriate. [Deployment and rollback](../howto/deploy-a-change.md)
