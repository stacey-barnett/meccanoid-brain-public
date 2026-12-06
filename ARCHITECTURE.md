# Architecture

This file describes the Meccanoid system **as it is built today**. It is the shared design document for work in this repo. Detailed device facts and how-tos still live under `docs/devices/` and `docs/howto/`. If this file and a device page disagree, treat the device page and the running code as the more detailed source, and fix this file in a follow-up pull request.

**How design changes are made:** ChatGPT owns proposed design changes. Those changes come in as pull requests that edit this file and add a decision record under `docs/decisions/`. A design is not agreed until that pull request is reviewed and merged. Codex does not invent architecture here; it implements scoped tickets against the accepted text.

The Grok Bot assistant is the lead and gatekeeper: he reviews work against this document, gates merges and deploys, and keeps status. Stacey approves architecture tradeoffs, safety-critical or motion-affecting changes, and every physical motion test. See [AGENTS.md](AGENTS.md) and [ADR 0001](docs/decisions/0001-repo-as-integration-point.md).

## Engineering priorities

Handoff recorded December 1, 2026. The independent review used `d592969`. Keep evidence, implementation status, approvals, and rollback procedures in this repository so assigned reviewers can continue the work without private conversations.

| Priority | Work |
|---|---|
| P0 | STOP correctness, serial command ordering, transport fault handling, and an explicit ESTOP recovery policy. Start with [S01 and S02](#december-2026-safety-review). |
| P1 | Run analytics and validation of recent deployments, clearance measurements, sonar reliability, audio consistency, and recognition quality. |
| P2 | Adaptive speed based on measured motion, stronger perception provenance, physical sensors, new arms, and expressive behavior. |
| P3 | Spatial memory, portability, further depth-model experiments, and autonomous docking. |

The dedicated Mac Home Assistant VM initiative is paused as of December 1, 2026. [Status and continuation point](docs/devices/home-assistant.md#mac-haos-vm-workstream-paused)

The [physical profile and proposed body upgrades](docs/devices/pi5.md#physical-profile) describe the existing Meccanoid G15 and the measurements needed before planning wider motion.

## Machines

| Machine | Address | Role |
|---|---|---|
| Pi 5 | <pi-ip> (`ssh pi5` as `admin`) | On-robot computer. Sole owner of the Arduino Nano serial port, through `motion-safety`. Cameras, explore, gamepad, voice satellite, audio select. Runtime `~/safety`. |
| M5 Pro Mac | <mac-ip> (user `YOUR_USER`) | Brain: conversation, sentry, depth and floor hints, heartbeat sender, Home Assistant state publisher, 3D viewer, and local LLMs (Ollama). Tracked repo `~/src/meccanoid-brain`. Deployed runtime `~/meccanoid-brain-v2`. Pulling the repo is not a deploy. |
| my-windows-pc | <pc-ip> | Admin workstation. Deploys and runs status and test from `%USERPROFILE%\meccanoid\repo`. |
| Home Assistant | <ha-ip>:8123 | Voice pipelines, TTS, Robot dashboard, and settings helpers. |
| Arduino Nano | USB on the Pi 5 | Servos, wheels (DRV8833), front and rear sonar. Source is `firmware/brain_fw/`. Flashed from the old Pi 3 (<old-pi3-ip>), not from the Pi 5. |

Power (installed 2026-11-19) is a Ryobi 18V pack feeding three buck rails. The table below follows [power.md](docs/devices/power.md):

| Rail | Set to | Feeds |
|---|---|---|
| Logic | 5 V / 5 A | Pi 5. The Nano is powered from the Pi over USB. |
| Wheels | 6.0 V | DRV8833 to both wheel motors. |
| Servos | 5.0 V | Meccanoid smart servos. |

STOP, the heartbeat trip, and ESTOP cut drive commands in software. They do not switch off power. The adapter's switch is the hardware power cut. `/state` still reports `battery_v` as empty; nothing measures the pack voltage yet.

## Pi 5 services

These are systemd --user units (linger is on). Settings live in `~/safety/safety.env` (never commit or print it). Secrets live in `~/safety/secrets.env` (mode 600). Unit files in `pi/systemd/` are not installed by deploy; copy a changed unit by hand.

| Unit | What it does | Ports |
|---|---|---|
| `motion-safety` (`pi/safety.py`) | Sole Nano owner. STOP, ESTOP, heartbeat, drive ramp, caps, and wheel trim. Final authority for every wheel and servo command. | HTTP :8780, heartbeat UDP :8781 |
| `meccanoid-explorer` (`pi/explorer.py`) | Explore, plus related follow, patrol, and calibrate loops. Drives only with `POST /drive` on localhost. | — |
| `meccanoid-cam` | Head cam (Logitech C930e): `/stream.mjpg`, `/snap.jpg`, `/pihealth`. | :8770 |
| `meccanoid-cam-floor` | Chest cam (Dell WB3023) for floor and obstacles. Hand-installed unit. | :8771 |
| `meccanoid-gamepad` | Xbox pad. Posts `/drive` on localhost. The B button is user `/stop`. Hand-installed. Off until the Home Assistant toggle is on. | — |
| `meccanoid-audio-select` | Switches the voice-satellite mic and speaker from Home Assistant picks. No motion. | — |
| `meccanoid-flight-watch` | Announces nearby planes from the local ADS-B receiver when the Home Assistant toggle is on. No motion. | — |
| `bb8` | Named in [AGENTS.md](AGENTS.md) as a Pi user unit. **TBD:** this repo has no unit file, code, or device page for it. |

The Home Assistant voice satellite ("Barnett Pi5 Voice") also runs on the Pi. Its config is not in git yet; see [pi5.md](docs/devices/pi5.md).

## Mac services

LaunchAgents `com.barnettlabs.meccanoid-{brain-v2,sentry,depth,hb,state-pub}` run from `~/meccanoid-brain-v2/`.

| App | What it does | Port |
|---|---|---|
| `brain_v2.py` | Conversation agent for Home Assistant Assist. Tools call motion-safety (`/mode`, `/stop`, `/arm`). It does not post `/drive`. | :8775 (LAN, bearer token) |
| `sentry.py` | Sentry: faces, waves, jokes, and explore quips. Gestures go through `/arm`. | — |
| `depth_steer.py` | Advisory head-cam depth hint `/hint`, Dell chest-cam floor hint `/floor_hint`, a debug view, and a shadow-only motion check `/motion`. Never bypasses motion-safety. | :8790 (LAN only, no auth, never port-forward) |
| `hb_sender.py` | HMAC-signed heartbeat to Pi UDP :8781. The code default is every 3 s (`HB_INTERVAL_S`). | — |
| `state_pub.py` | Mirrors motion-safety `/state` into Home Assistant sensors every 2 s, and Pi `/pihealth` every 30 s. | — |
| `view3d.py` | Live 3D view, started on demand. | — |

Legacy v1 on Mac ports 8765/8766 still runs and is **not managed here**. Do not modify, restart, or remove it without explicit authorization.

## Diagram

```mermaid
flowchart LR
  subgraph PI["Pi 5 (<pi-ip>)"]
    MS["motion-safety<br/>:8780 HTTP / :8781 UDP"]
    EX["explorer"]
    GP["gamepad"]
    CAM["cam_server head :8770"]
    FLOOR["cam_server floor :8771"]
  end
  NANO["Arduino Nano<br/>DRV8833, servos, front/rear sonar"]
  subgraph MAC["Mac brain (<mac-ip>)"]
    BR["brain_v2 :8775"]
    SE["sentry"]
    DP["depth_steer :8790"]
    HB["hb_sender every 3 s"]
    SP["state_pub"]
  end
  HA["Home Assistant<br/><ha-ip>:8123"]
  WIN["my-windows-pc<br/>deploy / test / status"]
  MS -- USB serial --> NANO
  EX -- "POST /drive (localhost only)" --> MS
  GP -- "POST /drive (localhost only)" --> MS
  EX -- "advisory /hint /floor_hint /motion" --> DP
  CAM -- MJPEG --> SE & DP
  FLOOR -- MJPEG --> DP
  HB -- "HMAC heartbeat UDP :8781" --> MS
  BR -- "/mode /arm /stop" --> MS
  SE -- "/arm" --> MS
  SP -- "GET /state" --> MS
  SP -- "GET /pihealth" --> CAM
  SP -- sensors --> HA
  HA -- "STOP: rest_command POST /stop" --> MS
  HA -- "then brain stop, continue_on_error" --> BR
  HA -- "other buttons and Assist" --> BR
  WIN -- "ssh / scp to Pi and Mac" --> PI
```

## Data and control flow

**Driving.** Only programs on the Pi may post `/drive`, and only to localhost. Explorer and the gamepad do this. motion-safety applies trim, the drive ramp, mode locks, caps, and STOP/ESTOP/heartbeat, then writes `D <l> <r>` on the Nano serial port. The Nano has its own cutoffs: `WDSTOP` if no `D` arrives for 500 ms, `SONARSTOP` when both wheels go forward and the front sonar reads under 15 cm, and `REARSTOP` when both wheels reverse and the rear sonar reads under 15 cm.

**Starting a mode.** Dashboard and voice commands other than STOP go to Home Assistant Assist, then to `brain_v2` on the Mac, which posts `/mode` to motion-safety. A mode command can auto-arm from idle or ESTOP when the heartbeat is healthy. There is no separate go/arming step for those commands (Stacey, 2026-10-30). Explorer then runs the behavior and posts `/drive`.

**STOP (PR #57, 2026-11-20).** The Home Assistant dashboard STOP buttons post `/stop` **straight to the Pi** first (`rest_command.meccanoid_stop` → `http://<pi-ip>:8780/stop`). They then tell the Mac brain with `continue_on_error`, so a dead Mac does not block STOP. `/stop` needs no token. The software requests zero drive after the optional ramp and targets normal `SAFE_IDLE`. The gamepad B button also posts `/stop`. The 0.12 s software ramp cap leaves end-to-end timing unmeasured. [Safety review](#december-2026-safety-review)

**ESTOP.** `POST /estop` also needs no token and targets the `ESTOP` state. The current implementation can leave ESTOP through a healthy-heartbeat mode command or token-authorized `/go`. Owner authorization still governs any agent-initiated clear or motion. [Proposed ESTOP policy review](docs/decisions/0006-estop-recovery-policy.md)

**Hints are advisory.** Depth, floor labels, camera `near_cm`, and sonar tell explorer how to steer or back up. They do not hard-stop the wheels and they do not bypass motion-safety. Sonar is not a safety device. A missing sonar reading is ignored.

**Settings.** Home Assistant sliders are test knobs. Explorer reads `GET http://<mac-ip>:8775/settings` once at the start of each Explore cycle. Other modes read once when they start. A failed read uses defaults. STOP and the heartbeat do not fetch settings.

**Deploys.** Only the Grok Bot assistant runs deploy, test, and status. From my-windows-pc: `scripts\win\deploy.ps1 --dry-run`, then the real deploy; then `scripts\win\test.ps1` and `scripts\win\status.ps1`. The Mac equivalents are `scripts/mac/deploy.sh`, `test.sh`, and `status.sh`. Deploy copies LF bytes from `git show` of `main`, writes timestamped backups, and restarts only the affected services. See [deploy-a-change.md](docs/howto/deploy-a-change.md).

## Safety authority

`pi/safety.py` (`motion-safety`) owns all motion. It is the only program that opens the Nano port. Language models, speech, sentry, and Home Assistant must not issue raw Nano commands or bypass it.

| Mechanism | What it does |
|---|---|
| STOP (`POST /stop`) | User stop. No token. Ease down, then ready/idle. Not a latch. |
| ESTOP (`POST /estop`) | Token-free emergency stop request. Current healthy-heartbeat re-arm paths include an accepted mode command. |
| Heartbeat | The Mac sends HMAC-signed beats to UDP :8781 every 3 s (code default). A warning is logged at 4 s with no power cut. A trip happens at 5 s. Recovery takes 3 good beats plus `/go`, or a healthy-heartbeat mode command. |
| Watchdogs | motion-safety expires a drive command (`MAX_DRIVE_MS` 400). The Nano `WDSTOP` zeroes the wheels if no `D` arrives for 500 ms. |
| Drive ramp | Soft start, soft stop, and reversals through 0. The STOP, ESTOP, and heartbeat-trip ramp has a 0.12 s software cap. |
| Time caps | Explore and sentry 3600 s. Roast code default 600 s (the live `safety.env` value has been 1800). Gamepad 1800 s. |
| Tokens | A bearer token is required on motion-safety writes except `GET /state` and `POST /stop` or `/estop`. The heartbeat is HMAC-signed. |

motion-safety initializes in `SAFE_IDLE`, disarmed and with zero drive target. The Nano watchdog remains independent of the Pi.

### December 2026 safety review

The table records the independent review against `d592969` and the results of two offline reproductions. Each item remains open. S01 and S02 were reproduced with fake Nano I/O. S03–S08 are source findings or design limitations. The recovered firmware source provides code evidence. Its exact correspondence to the flashed image remains unconfirmed. [Pi motion-safety](pi/safety.py) · [Recovered Nano firmware](firmware/brain_fw/brain_fw.ino) · [Nano provenance](docs/devices/nano.md)

| ID | Finding and evidence | Follow-up |
|---|---|---|
| S01 | **Reproduced offline.** A serial exception in `Safety.trip()` before finalization can leave the old logical state and arm flag in place with `stopping` set. The software had already cleared the drive target. | Specify how STOP and ESTOP finalize logical state and report a transport failure when the zero command cannot be confirmed. |
| S02 | **Reproduced offline.** A wheel command selected before STOP reached the fake serial sink after STOP had completed. `drive_tick()` checks before calling `Nano.cmd()`. Unlike the arm path, wheel traffic has no generation check after acquiring the shared port lock. | Specify wheel command revalidation at the serial ordering boundary, with coverage for both trips and transitions that invalidate queued drive commands. |
| S03 | **Policy review.** A normal, authorized mode command can auto-arm from ESTOP after the heartbeat recovers. The behavior was authorized on October 30, 2026. | Stacey to decide whether ESTOP requires an explicit reset separate from mode selection or a retained re-arm path with documented controls. [Proposed ADR 0006](docs/decisions/0006-estop-recovery-policy.md) |
| S04 | **Source finding.** Wheel writes can update `drive_sent` without checking for the expected reply. The drive loop logs serial exceptions and continues. There is no latched Nano transport fault. | Define valid acknowledgements, loss-of-communication behavior, and evidence required for recovery. |
| S05 | **Source finding.** The recovered firmware applies its sonar cutoffs while both wheels are commanded in the matching direction. A subsequent drive command can be accepted while the same obstacle persists. Pivots and maneuvers with one wheel stationary have limited coverage. | Characterize persistent obstacles and side or pivot coverage, then review where inhibition should live. |
| S06 | **Design limitation.** The Dell projects a straight-ahead body width and wheel paths. The arm envelope, forward protrusions, and footprint swept through a turn are unverified. | Verify the [physical profile](docs/devices/pi5.md#physical-profile) before using those clearances in motion planning. |
| S07 | **Design limitation.** The Nano acknowledges a servo position command. The reported position represents the last acknowledged command, with no measurement of physical joint position. | Report requested, acknowledged, and physically verified outcomes distinctly. |
| S08 | **Design limitation.** The 0.12 s ramp cap bounds the configured software ease-down calculation. Serial lock wait, I/O, firmware scheduling, and mechanical coast remain outside the measured evidence. | Define and measure both command latency and physical stopping time and distance before publishing an end-to-end bound. |

**Offline reproduction evidence.** An isolated checkout used a fixed clock and in-process fakes. For S01, faults injected at the ramp write, either zero-drive write, and the final stop command produced the finding for both requested stop states, eight cases in all. A fault-free control finalized `SAFE_IDLE`. For S02, thread events held a selected write at entry to the port lock until the STOP call returned and finalized `SAFE_IDLE`. Releasing it produced a late nonzero write and updated `sent_drive` in the fake. The two reproduction checks and all ten existing drive-ramp tests passed. Here, a reproduction pass means the reported defect was observed. Evidence covers software state and fake serial order. Physical outcome and frequency remain unmeasured. [Existing ramp tests](tests/test_drive_ramp.py)

Permanent regression tests now cover logical stop finalization under the injected failures and rejection of stale wheel writes. The S01/S02/S04 implementation was deployed on December 2, 2026. [Deployment record](#december-2-deployment-record) The findings stay open until physical validation. [Transport behavior and rollback](docs/devices/pi5.md#stop-and-nano-transport-recovery) Commission implementation, deployment, and any movement validation separately under [AGENTS.md](AGENTS.md). Motion-safety remains the sole Nano owner and final actuator authority. Keep independent hardware watchdogs and the direct stop path available even when speech, AI, or the network is slow. Treat requests, acknowledgements, and independent physical verification as separate evidence.

## Trust boundaries

- Everything listed here is LAN only. Nothing is exposed to the internet. Ports :8790 and :8770 must never be port-forwarded.
- `/drive` is localhost only. The Mac cannot drive the wheels directly.
- Secrets, tokens, and the Wi-Fi password live only in mode-600 env files on the devices. They are never committed, printed, or given to outside tools.
- Codex may use existing access for read-only Mac and Pi diagnostics as specified in [AGENTS.md](AGENTS.md#read-only-diagnostics). Credentials stay on the devices. Home Assistant access and production changes are outside that authorization.
- Face data and camera frames that may show people stay on the Mac. Do not send them to the cloud.
- Deploys go only through the Grok Bot assistant's deploy, test, and status scripts, run by the Grok Bot assistant.

## Safety-critical areas

Copied from [AGENTS.md](AGENTS.md). Changes that touch any of these need Stacey's explicit per-change approval before merging or deploying, even if the patch is small. The Grok Bot assistant's standing merge/deploy rule does not cover them.

- STOP / ESTOP
- Heartbeat
- Watchdogs
- Nano firmware
- Motor / servo control
- motion-safety
- Navigation and steering behavior
- Floor / obstacle avoidance
- Power protections
- HA actions that affect movement or safety

Physical motion tests also need Stacey's explicit OK first, per test or bounded session, with a 30 s cap and STOP afterward. See [AGENTS.md](AGENTS.md).

## Offline prototypes

**Social Core Phase 1 (PR #58).** The Speech Director and Social Coordinator are implemented for offline replay on the Mac. Run `python3 -m social_core.replay` from the checkout. The prototype uses synthetic events, a replay clock, and a fake speaker. STOP and ESTOP in the replay affect simulated speech only. The prototype has no service registration or deployment entry and does not connect to Home Assistant, the Pi, or motion-safety. [Replay and test instructions](docs/howto/social-core-replay.md)

## Phase 2: Social Core read-only shadow

**Stage A implemented for offline replay.** It wraps Phase 1 policy in bounded event ingestion, uses provisional mode sessions and per-run person tokens, and emits hypothetical speech decisions from prepared fixtures. [Stage A replay and fixture guide](docs/howto/social-core-stage-a.md)

**Stage B design accepted 2026-11-23.** The future, separately approved trial would observe a limited set of real events in a manually started Mac process. The following runtime limits and interfaces describe that trial. [ADR 0002](docs/decisions/0002-social-core-shadow-mode.md) · [Grok Bot review and R1–R10 resolutions](docs/decisions/0002-social-core-shadow-mode-review.md)

- **Inputs (Stage B):** only the existing Pi `GET /state` (polled at 1 Hz, 1.0 s timeout, backoff to 5.0 s after 3 failures) and the Mac-local `sentry.log` and `brain_v2.log`. **No change to motion-safety or `/state`**. Amendment 2026-11-24 (Sentry trial): read-only `GET /api/states` of exactly `media_player.barnett_pi5_voice_media_player` and `assist_satellite.barnett_pi5_voice_assist_satellite` (≤ 1/s each), and an opt-in Sentry `seen` log line (`SENTRY_SHADOW_LOG=1`, default off). No other producer is modified.
- **Producers in scope:** Sentry greetings and jokes, roasts, Explore jokes and vision quips, Explore talk (`pi/explore_talk.py`), flight watch (`pi/flight_watch.py`), and Assist. Explore talk and flight watch are unobserved in Stage B; Assist is visible only as processed turns; speaker playback and Assist listening are `unknown`.
- **Time and sessions:** Mac monotonic receipt time governs freshness; any time carried by the source is recorded separately as advisory only. Logs are tailed at a 1.0 s target interval, which is not a latency or event-age bound. Backlogged, historical, or uncertain-age observations are `stale` and never trigger speech decisions. Mode sessions are provisional and shadow-local, marked `observed`, `uncertain`, or `invalid` (queue overflow or a lost mode observation invalidates them).
- **Privacy:** anonymous per-run person tokens; recognized names, spoken text, frames, and audio are never written. Logs stay on the Mac: JSON Lines, 5 MB × 4 files, 7 days max.
- **Off by default:** refuses to start without `SOCIAL_SHADOW=1`; manual start only, `nice -n 10`, 60-minute self-stop, no LaunchAgent or deploy entry. Never in the same process as the heartbeat sender.
- **Known mismatches:** live STOP does not cut audio while the Social Core holds speech on STOP; live busy checks fail open while the shadow fails closed. Traces are policy evidence, not robot behavior.
- **Stages:** Stage A offline evaluation from fixtures (separate ticket), then Stage B read-only observation (separately approved trial). Live speech ownership, HA access, producer hooks, or `/state` changes are Stage C and need a new ADR and Stacey's approval.

## Live Sentry greetings

The first live Social Core change is an opt-in greeting policy inside Sentry. It uses Sentry’s existing TTS path and checks Home Assistant speaker and Assist state before a greeting. Alerts, jokes, and gestures continue through Sentry’s existing gates. [ADR 0003 and rollout](docs/decisions/0003-sentry-arrival-greetings.md)

## Interaction Director

The opt-in Director uses the existing Mac Brain HTTP service as a shared arbiter for Sentry and Explore speech. It checks the Pi's mode, Home Assistant's player, and the Assist satellite before starting unsolicited speech. Assist retains its reply path. Sentry and Explore schedule paired gestures after acceptance and use their existing asynchronous motion-safety paths. See the accepted decision and rollout. [ADR 0004](docs/decisions/0004-interaction-director.md) · [Mac configuration](docs/devices/mac.md#interaction-director)

## Cognitive Core v1

The opt-in Mac Brain component connects existing observations to conversation, initiative, and expression. The Brain observes Assist and player state in the background, reads motion-safety state, and samples the existing depth Follow hint only during Follow. Sentry posts recognized arrival and departure evidence and coarse scene measurements from frames it already uses. Pi Explorer reports observed progress, suspected stalls, and recovery results through a bounded worker. Evidence expires independently, and a visible face cannot establish speaker identity.

The conversation path keeps its existing working history and Ollama stream. Configurable personality, coarse current context, and up to three matched local memories guide ordinary replies. Long-term SQLite memory contains deliberately taught facts, selected anonymous Explore outcomes, and configured self-knowledge. The Interaction Director admits contextual speech and Assist retains its replies. All motion and mode authority stays with the existing command paths and motion-safety.

The Brain serves a versioned, read-only `GET /expression` payload for future displays and a bearer-protected `GET /cognitive/status` with freshness, configuration, counts, and recent policy decisions. Cognitive Core defaults to off in code. The November 24 deployment record shows it enabled on the robot. [ADR 0005](docs/decisions/0005-cognitive-core-v1.md) · [Configuration and rollout](docs/devices/mac.md#cognitive-core-v1)

## November 24 deployment evidence

| Change | Stage recorded in GitHub | Evidence still needed |
|---|---|---|
| Interaction Director | Implemented in #75 and documented active at 2:33 PM CT. | Later runs with speaker admission, playback evidence, and gesture outcomes. |
| Intelligent Exploration and Cognitive Core | Implemented in #81 and #82. Documented deployed together at 5:13 PM CT with Cognitive Core enabled. | Later Explore and interaction sessions with motion observations, stalls and recovery outcomes, and confirmed interaction behavior. |
| Arm, Assist, and Sentry reliability | Implemented in #84 and documented deployed at 6:23 PM CT. The robot-scoped Assist retry patch was recorded as applied at 7:07 PM CT. | Later data for compact-pose clearance, wall contact, greeting admission and playback, Assist retries, recognition quality, and audio gain. |

The rollout records establish deployment, service checks, and the state left after rollout. Subsequent physical validation remains unconfirmed in the evidence assessed for this handoff. Before claiming an improvement, analyze later local run logs against the applicable deployed versions and earlier incidents. Preserve gaps and separate command, acknowledgement, and observed behavior. The proposed unified offline run analyzer is a separate Codex assignment extending the existing navigation tool. Keep raw logs, faces, recordings, and credentials local. [Deployment history](CHANGELOG.md#unreleased--v22-candidate) · [Reliability rollout](docs/howto/reliability-interaction.md) · [Offline run analysis follow-up](docs/evaluations/navigation-perception-2026-11-23.md#later-run-analysis)

## December 2 deployment record

Stacey approved #88 at `58c48eb`, #93 at `b2873af`, and #92 at `ac37f5e` on December 2, 2026. Squash merges: #88 `2084ce5`, #93 `a12ef59`, #92 `80f22ec`. The Grok Bot assistant deployed `80f22ec` from my-windows-pc at 10:20 AM CT with the explicit range `8e399a9 80f22ec`. That range kept the Home Assistant step off. The HA config marker remains at `6df43fa`.

| Host | Files | Restarted | Health |
|---|---|---|---|
| Pi 5 | `pi/safety.py`, `pi/explorer.py`, new `pi/recovery_trace.py` | `motion-safety`, `meccanoid-explorer` | Both active, plus `meccanoid-cam`, `meccanoid-cam-floor`, and `meccanoid-audio-select`. `.deployed` is `80f22ec`. |
| Mac | `mac/brain_v2.py` | `com.barnettlabs.meccanoid-brain-v2` | `:8765/health`, `:8775/settings`, and `:8790/floor_hint` returned 200. `GET /expression` served. `.deployed` is `80f22ec`. |

**Tests.** The combined suite on `80f22ec` ran 475 tests in the Mac brain venv: OK, six skipped for missing historical fixtures. `node --test tools/expressive-eyes/eyes.test.js` passed 3/3.

**Idle verification.** After restart, `/state` read `SAFE_IDLE`, `armed` false, `mode` idle, `drive_requested` and `drive_acknowledged` `[0, 0]`, `wheel_state` acknowledged, and `transport_fault` null. An idle `POST /stop` returned HTTP 200 with `logical_stop` true, `wheel_stop_acknowledged` true, `state` `SAFE_IDLE`, and `transport_fault` null. No `~/safety/.nano-transport-fault` marker exists. ESTOP was not used or cleared. The historical ESTOP policy is unchanged and ADR 0006 remains Proposed.

**Recovery trace.** `~/.config/systemd/user/meccanoid-explorer.service.d/recovery-trace.conf` sets `EXPLORE_RECOVERY_TRACE=1`. The running Explorer environment shows it. Output goes to `~/safety/recovery-evidence.jsonl` and `.1` during Explore sessions.

**Preserved.** `COGNITIVE_CORE=1` and `INTERACTION_DIRECTOR=1` in the Mac env files, `DELL_TIMING=1` in the depth plist, and the Intelligent Exploration code defaults all have no overrides, as before. The Mac env files, LaunchAgent plists, Pi `safety.env`, and `secrets.env` have unchanged modification times. The SQLite memory file keeps its November 24 timestamp and hash. Nano firmware and Home Assistant were not changed.

**Rollback.** Backups are `~/safety/safety.py.bak-20261202-1020-80f22ec`, `~/safety/explorer.py.bak-20261202-1020-80f22ec`, and `~/meccanoid-brain-v2/brain_v2.py.bak-20261202-1020-80f22ec`. Restore those files per host with the [one-file rollback](docs/howto/rollback.md) steps, then restart `motion-safety`, `meccanoid-explorer`, and `com.barnettlabs.meccanoid-brain-v2`. The prior Explorer ignores `recovery_trace.py`. Prefer per-file restores here, because the one-command rollback also considers older HA config backups. Delete the trace drop-in and run `systemctl --user daemon-reload` before restarting Explorer to stop tracing. The older motion-safety does not read the transport-fault marker. If a fault is latched, keep the robot out of motion pending owner-approved recovery.

**Outstanding.** Physical validation of stopping time and distance (S08) and of transport-fault behavior under real faults remains open. No movement test was run. The ADR 0006 decision (S03) is pending. S05–S07 remain open. Replay future traces with `scripts/replay_recovery_trace.py` after Stacey's normal Explore use. The read-only eyes adapter needs separate approval. The HA config dir is behind `main` for `ha/settings_setup.py` and `ha/voice_drive.yaml`. Those HA changes were not applied in this rollout.

## Proposed / not built

These are ideas or evaluations, not running features. Do not describe them as shipped, and do not start the work without a ticket and the approvals above.

- **Kinect v1 evaluation.** Proposal only. If it is pursued, start with a read-only shadow mode (log what it sees; never steer or drive from it) until Stacey approves more.
- **ArUco marker localization** (DICT_4X4_50, 15 cm, IDs 0–11). Listed under Proposed in `CHANGELOG.md`. Design notes are kept outside this repo.
- **Pack voltage monitoring.** `/state` `battery_v` is still empty.
- **Voice-satellite config in git.** The satellite runs on the Pi; its config has not been copied into this repo yet.

## Open TBDs

- **`bb8` unit.** Named in AGENTS.md. This repo has no unit file, code, or device page for it.
- **Heartbeat interval docs.** `mac/hb_sender.py` defaults to 3 s, and the README safety rules match that. `docs/devices/mac.md` and the README overview diagram still say 1/s. This document uses the 3 s code default.
- Recovered Nano firmware in `firmware/brain_fw/` has not been re-flashed to confirm it matches what is on the board. See [nano.md](docs/devices/nano.md).
