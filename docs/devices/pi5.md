# Raspberry Pi 5 (robot body)

| | |
|---|---|
| Role | On-robot computer. It owns the Nano and runs the camera and explore |
| OS | Raspberry Pi OS based on Debian 13 (trixie), kernel `6.18.50+rpt-rpi-2712` |
| IP | <pi-ip> (pfSense static DHCP reservation). eth0 is primary (metric 100); Wi-Fi SSID profile is a backup (metric 600). Move and rollback: [Pi 5 address](../howto/pi5-address.md) |
| User | `admin`, reached from my-windows-pc as `ssh pi5` |
| Peripherals | Logitech C930e (`/dev/video0`, MJPG 640x480), Jabra SPEAK 510, Nano CH340 at `/dev/serial/by-id/usb-1a86_USB_Serial-if00-port0` |
| Also runs | HA voice satellite "Barnett Pi5 Voice" (LVA, wake word Hey Jarvis, pipeline Meccanoid). That config is not copied into git yet. It belongs in this same repo, under `pi/voice/`, when the files are on hand. Do not make a second repository. |

## STOP and Nano transport recovery

This implementation candidate addresses S01, S02, and S04 on the Pi. STOP and ESTOP invalidate pending wheel and arm commands and disarm before waiting on serial. ESTOP wins when the requests overlap. Wheel commands recheck their generation and applicable deadline at the serial boundary. A stop skips a stale ramp step and still attempts zero-drive and the Nano stop command. A command already admitted at the port can finish before the stop write. Keep the independent Nano watchdog in service. [December safety review](../../ARCHITECTURE.md#december-2026-safety-review)

- `/state` reports `drive_requested`, `drive_acknowledged`, `wheel_state`, `drive_ack_age_ms`, and `transport_fault`. The compatibility field `drive_sent` reports the acknowledged command or null. The acknowledgement is protocol evidence, with no physical wheel measurement.
- A failed serial operation or missing actuator acknowledgement latches a fault, disarms and clears targets, and triggers a best-effort STOP. Typed sonar no-echo and missing-range values preserve the existing measurement semantics. A silent sonar read clears the observation and checks the port with a typed probe. Delayed sonar data cannot satisfy that probe. Subsequent good replies and heartbeats alone leave the fault latched. The local `~/safety/.nano-transport-fault` marker retains it across restarts when storage is available. A marker write error is logged and the in-process latch remains active.
- `/stop` and `/estop` remain unauthenticated. They return HTTP 200 when the stop command is acknowledged. HTTP 503 with `logical_stop: true` means the service applied the logical stop and wheel confirmation is unavailable. Use the returned state and fault fields for diagnostics.
- Explicit recovery is bearer-authenticated `POST /transport/recover`. An operator first addresses the transport fault. The service requires idle, disarmed state, three healthy heartbeats without a warning, a typed Nano probe, and acknowledged zero and stop writes. Recovery clears the transport marker and leaves the robot disarmed. If ESTOP was set, it remains set. Existing ESTOP re-arm rules are tracked separately. [Proposed ADR 0006](../decisions/0006-estop-recovery-policy.md)

The fake-Nano tests cover contention, missing and unexpected replies, concurrent trips, and expired queued commands. Serial reads use an absolute deadline and consume available reply bytes. The ramp allows up to 80 ms for an already-issued step, with zero writes following it. A timed-out ramp leaves wheel acknowledgement unknown even if a later stop write receives a generic `OK`. The timing checks cover software scheduling and the fake port. The 0.12 s cap concerns the software ramp. Serial wait, firmware response, and physical coast prevent treating it as a verified stopping-time bound.

After Stacey approves the patch and rollout, the Grok Bot assistant can use the standard dry run, backups, deploy, and idle health checks for Pi motion-safety and Mac Brain. The Brain update reports unconfirmed stops correctly in conversation. Check the software state and the transport fields while idle. For rollback, restore both timestamped files through the normal workflow. Any outstanding transport fault remains a maintenance item during rollback. An older motion-safety version does not recognize the new marker, so keep the robot out of motion pending owner-approved recovery. [Deployment](../howto/deploy-a-change.md) · [Rollback](../howto/rollback.md)

## Physical profile

Owner measurements from the November 24 camera geometry work and the December 1 handoff. The G15 shoulders establish the nominal 12 in body width. The deployed projection uses the same nominal width for straight travel. [Dell geometry](cameras.md#dell-geometry-in-explore)

| Dimension | Value | Reference |
|---|---:|---|
| Shoulder-to-shoulder and nominal body width | 12 in / 30.48 cm | Across shoulders. |
| Chassis depth | 10 in / 25.4 cm | Front to back. |
| Maximum fingertip-to-fingertip span | 28 in / 71.12 cm | Both arms fully extended sideways. Resting and compact poses have separate, unverified envelopes. |
| Outside wheel width | 12.7 cm | Across the outside wheel edges. |
| Wheel track | 10.795 cm | Wheel center to wheel center. |
| Wheel diameter | 6.35 cm | Owner-recorded diameter. |
| Ground clearance | 0.5 in / 1.27 cm | Floor to chassis underside. |
| Front sonar height and setback | 40.64 cm / 5.08 cm | Height above the floor. The setback datum was unspecified in the measurement note. |
| Rear sonar height and setback | 38.1 cm / 5.08 cm | Height above the floor. The setback datum was unspecified in the measurement note. |
| Dell lens height and lateral offset | 22.225 cm / 0 cm | Above level floor and centered laterally. |
| Dell lens front setback | 3.81 cm | Behind both the body front and the leading wheel edge. |
| Dell pitch, effective vertical FOV, and resolution | 4° downward / 64.2° / 640×480 | Effective FOV inferred from the floor intercept under the documented projection assumptions. |
| First visible floor and configured allowance | About 26.7 cm ahead of wheels / 2 cm per side | Floor intercept measured 30.48 cm ahead of the lens. The allowance belongs to the straight-path projection. |

Verify the compact arm envelope in rest and compact travel gestures, forward reach and fixed protrusions, and the sweep through both arcs and pivots before relying on those dimensions for planning. Record pose, measurement datum, direction, and conditions. The current compact limits use servo command calibration. [Reliability rollout](../howto/reliability-interaction.md#arm-commands-and-safety)

### Proposed body architecture

Preserve the Meccanoid G15 appearance, modular mounts, and lightweight hands. Start each item as a separate ticket and preserve the existing physical profile. No item below authorizes a purchase, build, or physical test. [Approval and testing rules](../../AGENTS.md#non-negotiable-physical-safety)

#### Expressive eyes

Start with a software preview on an existing local screen. Consume the Mac Brain's read-only `GET /expression` and use versioned fixtures before connecting to the live read-only endpoint. Accept schema version 1, validate intensity and optional gaze, and interpolate toward fresh targets without extrapolating a missing axis. Convert the server's expiry to a local monotonic deadline after checking clock agreement. Return to neutral on expiry, network loss, malformed data, or an unsupported schema.

Acceptance is a fixture-driven demonstration of idle, attentive, and active expressions, with tests for null gaze, stale updates, clock skew, and reconnect. The renderer holds only display state. It needs no identity, raw sensor data, write token, motion commands, or new inference. A physical display and packaging can follow a separate review. [Expression contract](mac.md#brain-interfaces)

#### Single-joint experimental bench

First define the test record and simulate the actuator adapter. Record requested position and velocity, acknowledgement, measured angle, supply voltage and current, temperature, load setting, faults, and timestamps. Use an independent angle reference. Prepare a test sheet for unloaded and representative loaded travel, repeated reversals, static hold, blocked travel, communications loss, and power loss. Keep the fixture isolated from the robot, restrained, and accessible to an independent power cut in any later approved test.

The bench report must quantify usable torque, peak and steady current, temperature rise, noise, backlash, repeatability, trajectory smoothness, and behavior after loss and restoration of power. Set pass limits from component ratings and the measured G15 load and envelope before any powered run. Require documented bounded travel and a predictable loss-of-power outcome before extending the prototype. A powered bench test requires its own owner-approved setup and stop method.

#### Three-axis arm

After the bench gate, design one removable arm around shoulder lift, shoulder rotation, and elbow flexion. Reserve mounting and cable space for a fourth axis. Reuse the lightweight hand or a simple mechanical substitute. Measure rest, maximum reach, compact travel poses, forward protrusion, and turn sweep using the existing chassis datums.

Keep a hardware-independent gesture request with joint targets, limits, deadline, and cancellation. Separate controller admission, acknowledged commands, and measured position, temperature, and load where supported. Route attached actuation through the approved motion-safety authority and keep STOP, watchdogs, limits, and the compact travel interlock independent of gestures or AI. First validate the adapter with simulated stale commands, conflicting requests, lost feedback, and power recovery. A later physical gate checks the complete envelope, power margin, cable clearance, and fail behavior before a second arm or fourth axis.

#### Wheel encoders and chassis IMU

Begin with read-only acquisition and replay. Record monotonic sample time, per-wheel signed count, device health, and chassis angular rate and acceleration in a documented coordinate frame. Calibrate direction, effective wheel circumference under load, encoder counts per revolution, and stationary IMU bias. Detect missing samples and compare commanded direction, independent wheel rotation, camera motion, and yaw. Keep disagreement and wheel slip explicit.

Acceptance is replay coverage for stops, straight runs, turns, reversals, slip, null samples, and timestamp gaps. Require later owner-approved straight and turn reference measurements and quantify error and latency before using the observations for speed or steering.

#### Side proximity and contact sensing

Begin with a read-only fixture and a coverage map for left and right arcs, pivots, and front or rear overhang. Preserve range validity, timestamps, mounting position, and sensor health. For contact, log the side, debounced transition, and explicit release. Test no echo, stale range, angled and low targets, a stuck switch, and disconnection as distinct cases. Compare coverage against the measured compact swept envelope. Any later stop integration needs an independent review of motion-safety ownership and a powered acceptance plan.

## Apps
| App | Purpose | Path on device | Starts via | Ports | Log |
|---|---|---|---|---|---|
| `safety.py` | motion-safety. Sole Nano owner; STOP, heartbeat, sonar, caps, wheel trim | `~/safety/safety.py` | systemd user unit `motion-safety` (linger on) | 8780 HTTP, 8781 UDP | `~/safety/safety.log` |
| `limits.py` | Hard arm range table (raw 0–255) used by safety | `~/safety/limits.py` | imported | – | – |
| `explore_talk.py` | Explore talk (2026-11-19): a short line with each Explore arm move (start, obstacle, floor edge, strut) and a sign-off when Explore ends, through HA `tts.speak` (`tts.kokoro`) on `media_player.barnett_pi5_voice_media_player` (the Robot speaker pick, Jabra or Bluetooth). Voice from `input_select.meccanoid_voice`, read once at Explore start. Shuffled lines, no repeats until a pool is used up; skips while the speaker is playing. Speech only. `EXPLORE_TALK=0` off | `~/safety/explore_talk.py` | imported by `explore_arms.py` via `explorer.py` | none (outbound to HA) | `~/safety/explorer.log` (`talk ...` lines) |
| `explore_arms.py` | Compact elbow-only Explore cues. Sends whole sequences to motion-safety, which owns rest and drops automatic keyframes during avoidance and recovery. `EXPLORE_ARMS=0` off, `EXPLORE_ARMS_COOLDOWN_S`, `EXPLORE_ARMS_STRUT_S` | `~/safety/explore_arms.py` | imported by `explorer.py` | – | `~/safety/explorer.log` (`arms ...` lines) |
| `explorer.py` | Explore behavior, drives only via `/drive`, uses depth hint if <1 s old | `~/safety/explorer.py` | user unit `meccanoid-explorer` (owner enabled it on the Pi 2026-11-06 without a wheels-up test; no completed physical test is recorded here) | – | `~/safety/explorer.log` |
| `cam_server.py` | MJPEG camera, 15 fps, head cam (Logitech C930e by USB name) | `~/meccanoid/body/vision/cam_server.py` (repo: `pi/vision/cam_server.py`) | user unit `meccanoid-cam` | 8770 (`/snap.jpg`, `/stream.mjpg`, `/stats`, `/pihealth`) | journal (`journalctl --user -u meccanoid-cam`) |
| `cam_server.py` (`CAM_ROLE=floor`) | Chest cam (Dell WB3023 by USB name): the floor and obstacle camera. See `docs/devices/cameras.md` | same file | user unit `meccanoid-cam-floor` (hand-installed) | 8771 | journal (`journalctl --user -u meccanoid-cam-floor`) |
| `audio_select.py` | Robot mic / speaker selector. Listens to HA (websocket `subscribe_trigger`) for `input_select.meccanoid_robot_mic` and `input_select.meccanoid_robot_speaker`, writes `~/.config/meccanoid/lva-audio.env`, restarts LVA, posts `sensor.meccanoid_robot_audio`. Missing device falls back to the other one. No motion | `~/safety/audio_select.py` (repo: `pi/voice/audio_select.py`) | user unit `meccanoid-audio-select` | none (outbound to HA) | journal (`journalctl --user -u meccanoid-audio-select`) |
| `flight_watch.py` | Flight watch. Polls `input_boolean.meccanoid_flight_watch` every 5 s. When on, it reads the Flights sliders and voice once, polls `http://<adsb-ip>:8080/data/aircraft.json` every 5 s, and announces planes inside both limits through HA `tts.speak` (15 min per aircraft, waits while the speaker plays). `--dry-run` logs the nearest aircraft's phrase. No motion | `~/safety/flight_watch.py` (repo: `pi/flight_watch.py`) | user unit `meccanoid-flight-watch` | none (outbound to HA and the ADS-B receiver) | `~/safety/flight_watch.log` |
| `p2test.py`, `p2hw.py` | Phase 2 test clients (p2hw drives hardware, run only with Stacey present) | `~/safety/` | manual | uses 8780 | stdout |

Python venv: `~/meccanoid/.venv`. Unit files: `pi/systemd/` → `~/.config/systemd/user/`.

## Env var names (values never in git)
- `~/safety/safety.env`: `SERIAL`, `FLOOR_BLOCK`, `FLOOR_REQUIRED`, `CAP_EXPLORE_S`, `CAP_SENTRY_S`, `CAP_ROAST_S`, `CAP_GAMEPAD_S` (default 1800, the longest one gamepad mode may run before it returns to idle), `HB_WARN_S`, `HB_TRIP_S`, `HB_TS_SKEW_S`, `HB_RECOVER_BEATS`, `DRIVE_HZ`, `RAMP_UP_S` (0.25), `RAMP_DOWN_S` (0.10, STOP/ESTOP/trip capped at 0.12), `RAMP_STEP_S` (0.025), `RAMP_START` (90), `MAC_BRAIN_URL`, `SHUTDOWN_DRY`
- `~/safety/secrets.env` (mode 600): bearer token and heartbeat key
- `~/safety/secrets.env` also holds `HA_TOKEN` for the trim write-back (never commit it, never log it). `HA_URL` may be set in the explorer environment (default `http://<ha-ip>:8123`).
- Setting `INTERACTION_TOKEN` in `~/safety/secrets.env` routes Explore commentary through the Mac Brain's Interaction Director. Explore requests the line on its existing arm worker and moves the arms only after admission and a fresh Explore mode check. A held or expired line, absent Director, or `EXPLORE_TALK=0` skips the associated gesture. The directed path also skips the Explore sign-off after the mode ends. [Activation and rollback](mac.md#interaction-director)
- explorer: `DEPTH_HINT`, `DEPTH_HINT_URL`, `DEPTH_HINT_MAX_AGE`, `FLOOR_HINT` (`0` turns the floor steer off), `FLOOR_CORRIDOR` (default `1`, corridor-aware floor decisions; `0` restores the pre-2026-11-16 calls), `MOTION_STALL` (default `1`, use Mac `/motion` `stall_suspect` to recover in about 2 s and always turn after a sonar/stall/blind avoid; `0` restores the 10 s rule and the old no-turn skip), `MOTION_HINT_URL` (default `http://<mac-ip>:8790/motion`), `FLOOR_HINT_URL` (default `http://<mac-ip>:8790/floor_hint`, the Dell chest cam since 2026-11-19), `CAM_EARLY_CM` (80, arc toward the more open side when the Dell sees something this close ahead), `CAM_BACK_CM` (30, short backup and turn), `CAM_SIDE_CM` (45, arc gently away from a close side), `CAM_BACKUP_S` (0.8), `CAM_HOLD_S` (0.8, brief carryover for close Dell cues), `CAM_DIFF` (1.3), `SAFETY_URL`, `BRAIN_SETTINGS_URL` (default `http://<mac-ip>:8775/settings`), `EXPLORE_SPEED`, `EXPLORE_TURN_SPEED`, `EXPLORE_KICK_S` (default 0.3), `EXPLORE_DRIVE_S` (default 1.75), `EXPLORE_REST_S` (default 0.7), `EXPLORE_BACK_S` (default 1.5, the longest backup when the floor camera is guiding; 0 skips it), `EXPLORE_TURN_MAX_S` (default 0.9, cap for the post-backup turn), `EXPLORE_STEER` (default 65, 0 is stop-and-turn), `FLOOR_ARC_STEER` (default 60, the least strength a floor-edge arc uses; at full speed the inner wheel drops to 156; the Steer slider wins when higher), `FLOOR_FAR_PERSIST_S` (default 1.0, an unsure far-band side that keeps reading the wrong floor this long is believed instead of the near band; 0 off), `EXPLORE_TURN_CM`, `EXPLORE_BACK_CM`, `EXPLORE_BOOST`, `EXPLORE_BOOST_S`
- Intelligent Exploration uses Dell motion for progress and bounded recovery in Explore mode. The previous head-flow recovery path is available with `INTELLIGENT_EXPLORE=0`. [Settings and rollback](cameras.md#intelligent-exploration)
- gamepad: `SAFETY_URL`, `BRAIN_SETTINGS_URL`, `GAMEPAD_DEADZONE` (default 0.18), `GAMEPAD_HOLD_S` (default 0.5, input gap while the dead-man is held), `GAMEPAD_POLL_S` (default 1), `GAMEPAD_WAIT_S` (default 2). The user unit is `meccanoid-gamepad` (`pi/systemd/meccanoid-gamepad.service`); deploy does not copy unit files — install it by hand to `~/.config/systemd/user/` and `systemctl --user daemon-reload && systemctl --user enable --now meccanoid-gamepad`. Needs `evdev` in `~/meccanoid/.venv` and the `admin` user in the `input` group. Off until `input_boolean.meccanoid_gamepad_drive` is on and a pad is connected.
- cam: `CAM_DEV`

The code default for `CAP_ROAST_S` is 600. The live value in `safety.env` is **1800** (checked 2026-11-02).

## Changes from defaults
- systemd user services with `loginctl enable-linger` so they run without a login.
- `/etc/sudoers.d/020_meccanoid-shutdown` allows only `/sbin/shutdown -h now` and `/sbin/shutdown -r now` (used by `POST /shutdown` and `POST /reboot`). The repo copy is `pi/sudoers/020_meccanoid-shutdown`.
- `config.txt`: `dtoverlay=disable-wifi` commented out (Wi-Fi enabled). Backup `config.txt.bak-20261030-wifi`.
- LVA drop-ins `host-eth0.conf` and `mac-pin.conf`.
- `LISTEN_DURING_WAKE_SOUND=1` on LVA.
- 2026-11-10 audio selectors: LVA drop-in `zz-audio-select.conf` (repo `pi/voice/`, installed by hand with sudo into `/etc/systemd/system/linux-voice-assistant.service.d/`) clears the Jabra-only start condition and reads `~/.config/meccanoid/lva-audio.env`. Without that env file LVA uses the base unit's Jabra devices. `wait-for-jabra.conf` and udev `99-jabra-lva.rules` stay (plug-in still starts LVA).
- 2026-11-10: the webcam mic is enabled in PipeWire again. `51-meccanoid-no-webcam-mic.conf` moved to `~/.config/wireplumber/51-meccanoid-no-webcam-mic.conf.bak-20261110-audioselect`. Video on :8770 is unaffected.
- 2026-11-10: Bluetooth speaker (address set in `BT_SPEAKER_MAC`, never committed) paired and trusted, A2DP only (`81-bluez-a2dp-only.conf`, repo `pi/voice/`), so its mic is never used. Headless BT audio via `80-bluez-headless.conf` (seat monitoring off). Volume 40%.
- No deploy key on the Pi by design: it gets code by `scp` from my-windows-pc, not git.

## Backups and rollback
- Deploy saves each replaced file as `<file>.bak-<YYYYMMDD-HHMM>-<shortsha>` next to it. It does not copy `secrets.env`.
- Older backups: `*.bak-20261030-*`, `explorer.py.bak-20261031-v21`, `~/safety-and-units.bak-20261030-explorer.tgz`.
- Restart is `ssh pi5 'systemctl --user restart motion-safety'` (or `meccanoid-explorer` / `meccanoid-cam`). Restarting motion-safety comes up idle/ready with wheels stopped.
- Turn off the depth hint without a code change: set `DEPTH_HINT=0`. Turn off the floor steer with `FLOOR_HINT=0`. Turn off only the corridor rules with `FLOOR_CORRIDOR=0` in a drop-in (`systemctl --user edit meccanoid-explorer`, add `[Service]` and `Environment=FLOOR_CORRIDOR=0`, then `systemctl --user restart meccanoid-explorer`). Turn off Fix B (fast stall and forced post-avoid turn) the same way with `Environment=MOTION_STALL=0`. The floor hint is a steering aid, like sonar. It does not hard-stop the wheels and it does not use `POST /floor`.
- See [rollback](../howto/rollback.md).

## Motors

Wheel power goes through the Nano. Since 2026-11-19 all power comes from a Ryobi 18V battery through three buck converters; see [power.md](power.md).

## What can block
Explore reads the Mac `GET /settings` once at the start of each drive/rest cycle (1.5 s). A failed read uses the env defaults for that cycle. There is no saved copy and no second read until the next cycle. Joke on/off while exploring is read on the Mac when Explore mode starts, not on each of these short cycles. `wheel_trim` from that read is sent on each `/drive`. motion-safety stores the last `trim` it accepted (0 at startup) and applies it when it builds `D`. It does not call the network. A `/drive` without `trim` keeps that last percent, so a manual drive uses whatever explore set last, or 0 if explore has not set one. Negative slows the left wheel, positive the right, and only the magnitude changes. A spin is not trimmed. The slow wheel is not taken below 110, and a command already under 110 is not raised. `/state` includes `wheel_trim`. STOP and the heartbeat do not fetch settings.

The drive loop sleeps 0.2 s between wheel commands when steady and 0.025 s while the drive ramp is moving (ramp-up 0.25 s, ease-down 0.10 s, reversals pass through 0; STOP, ESTOP and heartbeat trips have a 0.12 s software ramp cap) and gives HTTP calls a 1 s timeout. Sonar is read on its own loop, only during explore, and does not hold the state lock while it talks to the Nano. STOP and the heartbeat trip request `D 0 0`. End-to-end stopping remains unmeasured. [Safety review](../../ARCHITECTURE.md#december-2026-safety-review) The camera server uses a threaded HTTP server; one snapshot request can wait up to 3 s for a frame, and that wait stays on the camera request, not on the wheel loop. An arm job does not hold the state lock during serial I/O. The Nano port still serializes individual commands. The arm worker checks state and cancellation between writes, and the wheel loop does not wait for the job. See the [compact arm and audio diagnostics rollout](../howto/reliability-interaction.md).

### Cognitive Core observations

When the Mac Brain advertises Cognitive Core through the existing `/settings` read and the Pi has its existing Interaction Director token in `~/safety/secrets.env`, Explorer reports Intelligent Exploration progress, suspected stalls, and recovery outcomes to the Mac Brain. A bounded background worker drops stale events and skips retries. The telemetry takes no part in the drive decision or floor hint path. Assistance speech also requires Explore Talk, repeated recovery attempts, and a successful idle request. [Combined rollout](mac.md#cognitive-core-v1)
