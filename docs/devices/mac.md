# Mac (brain)

| | |
|---|---|
| Role | Brain: conversation, sentry, depth hint, heartbeat, HA publisher, 3D viewer |
| Hardware/OS | Apple Silicon Mac (MPS), model `Mac17,8`, macOS 27.2 (build 26B123) |
| IP | <mac-ip>, user `YOUR_USER` |
| Run dir | `~/meccanoid-brain-v2/` (what launchd runs) |
| Repo clone | `~/src/meccanoid-brain` (pulled with a read-only deploy key) |

## Apps
| App | Purpose | Starts via | Port | Log |
|---|---|---|---|---|
| `brain_v2.py` | OpenAI-compatible conversation agent for HA Assist; tools call motion-safety | LaunchAgent `com.barnettlabs.meccanoid-brain-v2` (uvicorn) | 8775 | `brain_v2.log` |
| `sentry.py` | Sentry behavior: faces, waves, jokes, 60 min cap. `SENTRY_SHADOW_LOG=1` in `sentry.env` (default off) adds one `seen <name|unknown> faces= cos_sim= obs_age_max_s=` line per recognition for the Social Core shadow (`shadow_log.py`, ADR 0002) | LaunchAgent `…-sentry` | – | `sentry.log` |
| `camstream.py` | Shared MJPEG reader of Pi `/stream.mjpg`, falls back to `/snap.jpg` | imported by sentry, depth, view3d | – | – |
| `quips.py` | Explore vision quips: one head-cam frame every 25–40 s to the local Ollama `qwen2.5vl:7b` on this Mac, one sarcastic line (≤22 words) spoken with `say()`. Frame in memory only, never to disk or cloud; silence on error or a reply over 8 s. Skips while `BUSY_UNTIL` or the Pi voice player is playing. Swearing follows the `roast_profanity` setting (read at Explore start). Env in `sentry.env`: `EXPLORE_QUIPS=0` off, `EXPLORE_QUIP_MIN_S`/`MAX_S`, `EXPLORE_QUIP_TIMEOUT_S`. Log line `explore quip` | imported by sentry | – | `sentry.log` |
| `gestures.py` | Arm gestures | imported | – | – |
| `roast.py` | Roast-mode material | imported | – | – |
| `depth_core.py` | Depth Anything V2 Small step on MPS | imported | – | – |
| `depth_steer.py` | Advisory steering hint `/hint` from the head cam (turn-side fallback), `/wake`. Model loads only during explore or 60 s after `/wake`; 4–8 Hz. `/floor_hint` (also `/floor_hint_dell`) comes from the **Dell chest cam** since 2026-11-19 (`dell_worker`, about 4 Hz, own depth model): wood/rug/carpet per left/center/right (2-of-3 vote), `wood_frac`, `conf`, `glare_frac`, `near`, `raw`, plus `clear`, `near_cm`, `blocked` and `range_state` per zone, `blind_cm`, `wheel_floor`, `source: "dell"`. Logs to `dell_floor.jsonl` and keeps an overlay every 3 s (last 300) in `dell_floor/` on the Mac. `/floor_view.mjpg` and `/floor_view_dell.jpg` show the Dell overlay (`FLOOR_VIEW=0` off). The head-cam floor labeler is retired | LaunchAgent `…-depth` | 8790 LAN only | `depth.log` |
| `dell_motion.py` | Tracks visible floor features on the fixed Dell camera in a separate depth-service worker. Reports travel and yaw evidence on `/floor_hint` with an independent age. [Intelligent Exploration](cameras.md#intelligent-exploration) | imported | – | – |
| `dell_floor.py` | Projects the Dell depth profile to a provisional wheel-relative obstacle distance and classifies visible wheel-path floor using the existing surface rules. [Geometry and tuning](cameras.md#dell-geometry-in-explore) | imported | – | – |
| `floor_hint.py` | Zone-mean floor labels used by `dell_floor.py` (the head-cam strip defaults below are no longer used for driving). Wood is cherry/red-brown (`FLOOR_H_WOOD` 22 or `FLOOR_H_WRAP` 165) and saturated (`FLOOR_S_WOOD` 134) or dark. Hue `FLOOR_H_RUG_LO`–`FLOOR_H_RUG_HI` (35–150) with saturation is `rug`. Low saturation, including off-white, is carpet. `FLOOR_V_BRIGHT` (200), `FLOOR_HZ` (5). **v2** (default; `FLOOR_V2=0` = v1): drops specular glare (`FLOOR_GLARE_V` 220, `FLOOR_GLARE_S` 110, plus a halo of `FLOOR_HALO_PX` 15 px at `FLOOR_HALO_V` 185) before the mean, but never in a piece with pile texture (`FLOOR_TEX_PILE` 16), so carpet and the off-white rug stay carpet. Reports wood fraction and a 0–1 confidence; a confident non-wood near band skips the vote (`FLOOR_BYPASS_CONF` 0.6) | imported | – | – |
| `motion_check.py` | **Shadow only** (2026-11-16). DIS optical flow on the lower floor band, compared with motion-safety `drive_sent` (read from `/state` about 2.5 Hz while the floor labeler runs). `GET :8790/motion` returns `moving` (null when the floor has too little texture), `flow_px`, `dx`, `dy`, `texture`, `drive`, `commanded`, `agree`, `stall_suspect` after `MOTION_STALL_S` (1.5 s) and `unexpected`. Logs to `depth.log` (`motion shadow:` lines). It never steers and Explore's 10 s stall rule is unchanged. `MOTION_CHECK=0` off; `MOTION_MOVE_PX` (1.0) | imported by `depth_steer.py` | 8790 | `depth.log` |
| `view3d.py` | Live Open3D point-cloud view. Default window 1600×1000 points (fits the 1728×1117 logical Retina panel, not the 3456×2234 pixel buffer). Override with `--width`/`--height` or `VIEW3D_WIDTH`/`VIEW3D_HEIGHT` | manual: `~/Desktop/Meccanoid-3D-Viewer.command` or `view3d.py` | – | terminal |
| `hb_sender.py` | Heartbeat to Pi UDP 8781, 1/s, HMAC-SHA256 | LaunchAgent `…-hb` | – | `hb_sender.log` |
| `state_pub.py` | Mirrors motion-safety `/state` into HA `sensor.meccanoid_*` every 2 s, and Pi 5 health (cam_server `/pihealth`) every 30 s | LaunchAgent `…-state-pub` | – | `state_pub.err` |

Logs sit in `~/meccanoid-brain-v2/`. Plists are copied to `~/Library/LaunchAgents/`.

The [Social Core replay](../howto/social-core-replay.md) runs offline from the repository with `python3 -m social_core.replay`. It uses a fake speaker and synthetic inputs on the Mac. The [architecture](../../ARCHITECTURE.md#offline-prototypes) records its implementation and deployment status.

The Phase 2 Stage A evaluator runs offline from the checkout. It replays synthetic or sanitized fixtures and streams hypothetical decisions to stdout. [Stage A replay and fixture guide](../howto/social-core-stage-a.md)

The Stage B draft adds a manual Sentry observer for an owner-approved trial. It compares hypothetical Social Core greetings with logged Sentry attempts. [Stage B run and reconciliation guide](../howto/social-core-stage-b.md)

## Env var names
- `brain.env`, `hb.env`, `ha_pub.env` (mode 600, never in git): see [`.env.example`](../../.env.example)
- Depth: `DEPTH_PORT`, `DEPTH_BIND`, `DEPTH_HOLD_S`, `DEPTH_MAX_HZ`, `DEPTH_MODEL`, `DEPTH_INPUT`, `SAFETY_URL`, `STREAM_URL`, `SNAP_URL`; plist sets `PYTORCH_ENABLE_MPS_FALLBACK=1`, `HF_HUB_DISABLE_TELEMETRY=1`
- Sentry: `USE_STREAM` (`0` uses snapshots only). `SENTRY_SOCIAL_GREETINGS=1` opts into arrival greetings after an approved Sentry restart. [Enable and roll back](../decisions/0003-sentry-arrival-greetings.md#follow-up)
- Scripts: `MECC_REPO`, `MECC_DIR`, `PI_IP` (`status.sh` defaults `PI_IP` to `<pi-ip>`)
- Pi URL defaults in the Mac apps are `<pi-ip>` when `PI_HOST`, `SAFETY_URL`, `STREAM_URL`, `SNAP_URL`, `SAFETY_STATE_URL`, or `CAM_STATS_URL` is unset. The mode-600 env files on the Mac override them and are not in git. [Pi 5 address](../howto/pi5-address.md).

## Changes from defaults
- Five LaunchAgents `com.barnettlabs.meccanoid-{brain-v2,sentry,depth,hb,state-pub}`.
- Two venvs: `.venv` (brain and sentry) and `.venv-depth` (torch/MPS and **open3d pinned to 0.19**).
- macOS Local Network permission granted to Python so launchd jobs can reach the LAN.
- Face data and model weights stay on the Mac and are git-ignored.
- Read-only GitHub deploy key for `~/src/meccanoid-brain`.
- v1 (ports 8765/8766) still runs and is **not touched**.

## What can block
`GET /map.png` is a coarse map built from the Pi's drive commands. It is approximate. `POST /map/reset` or the phrase `reset map` clears it.

`/settings` reads Home Assistant once per call and keeps nothing. The Pi explorer calls it once per explore cycle. Sentry, roast, and the explore joke watcher each call the same read once when that mode starts and hold the dict until the mode ends. A one-shot chat roast uses the copy taken when brain-v2 starts. If Home Assistant is down, that run uses the defaults. There is no refresh thread. `wheel_trim` is one of the explore-cycle keys. The Mac does not send drive commands for it. A streamed chat reply sends tokens as they arrive and always finishes the stream. `state_pub.py` and `hb_sender.py` are their own programs; a slow Home Assistant call (up to 3 s for state, 1 s for the heartbeat check) does not stop the wheels. `GET /health` on the brain is synchronous and can take a few seconds. It is not on the drive path.

## Dell hint publication

The Dell worker publishes the complete advisory hint after depth inference, classification and voting. It then fetches Pi state, appends the existing JSONL record and handles the overlay, image saving and pruning on the same worker. The hint keeps the existing wall-clock timestamp taken after classification and before voting. Both floor hint URLs still calculate age from that timestamp. The Pi's one-second freshness check still applies.

Set `DELL_TIMING=1` in the Mac depth process environment to add one numeric line per completed diagnostic cycle to `depth.log`. Timing is off by default. All fields are in milliseconds. `receipt_at`, `classified_at` and `published_at` are monotonic offsets from cycle start. Receipt marks the end of the JPEG read on the Mac. The classification offset includes voting. `retrieve_decode`, `inference`, `classify_vote`, `publish`, `state`, `jsonl`, `overlay_files` and `cycle` measure elapsed stages. `cycle` includes model loading when needed and excludes the rate-limit sleep. `interval` measures consecutive publications during an active span. A dash indicates the first publication in the span. Timing output follows diagnostic work.

Slow diagnostics can still delay the next frame. The camera interface provides JPEG bytes without a reliable frame identifier or exposure timestamp, so the timing fields describe Mac processing. Effects on live publication intervals and Pi hint acceptance remain unmeasured. Offline evaluation

For an approved rollback, restore the timestamped `depth_steer.py` backup from the rollout and restart only the Mac depth LaunchAgent. Confirm `/floor_hint` and `/floor_hint_dell` return JSON. [Single-file rollback](../howto/rollback.md) · [Service restart guide](../howto/restart-a-service.md)

## Interaction Director

The Mac Brain's `/interaction/offer` endpoint coordinates Sentry greetings and jokes, Roast, and Explore jokes, quips, and Pi commentary. Unknown HA or Pi state, activity in Assist, and an in-flight or recently accepted utterance all cause optional speech to be dropped. Assist replies use their existing pipeline. The Director sends one Kokoro request per accepted interaction using Sentry's configured player and provider and the producer's selected voice. HA activity is sampled just before the send, so Assist may still start after that check. The Director leaves playback control to HA and flight watch keeps its existing speech path.

Sentry can wave once per confirmed arrival, after a greeting is accepted. Unknown-face alerts keep their independent schedule. Roast and Explore pair their existing gestures with accepted speech. A successful response means Home Assistant accepted the request. Motion-safety still determines whether gestures can run.

1. After Stacey approves merge and rollout, the Grok Bot assistant runs the standard my-windows-pc dry run and deploy with the feature off. Verify the plan targets the Mac Brain and Sentry and the Pi Explorer. This change does not require a Home Assistant config update or a motion-safety restart.
2. While the robot is idle, configure the same new speech-only `INTERACTION_TOKEN` in the Mac `brain.env` and Pi `~/safety/secrets.env`, both mode 600. Do not reuse either service's existing credentials. Restart the Pi Explorer first. It temporarily drops Explore commentary and paired gestures until the Mac Director is active.
3. Set `INTERACTION_DIRECTOR=1` in Mac `brain.env` and restart Brain and Sentry together. Verify service health through the Grok Bot assistant's normal checks. Any movement trial, including gestures, needs separate explicit authorization.
4. For rollback, clear `INTERACTION_DIRECTOR` and restart Brain and Sentry. Remove `INTERACTION_TOKEN` from the Pi secrets file and restart the Explorer while idle to restore its standalone talk and gestures. Use the timestamped backup set if code rollback is needed.

[Decision record](../decisions/0004-interaction-director.md) · [Deploy guide](../howto/deploy-a-change.md) · [Rollback guide](../howto/rollback.md)

## Cognitive Core v1

Cognitive Core runs inside Brain v2 on the Mac. Sentry supplies recognition and derived brightness or scene-change evidence from frames it already uses. Recognized arrivals and returns reuse Sentry's confirmed-absence policy. Unknown-face alerts and specialized Roast stay on their existing paths. Follow mode's existing person box can steer the simulated gaze and indicate apparent approach. A growing box can also reflect the robot's motion. Front sonar provides obstacle range and cannot identify a person.

Brain polls the configured Assist and speaker entities and motion-safety in the background. It can see an active Assist turn and actual audio playing on the configured speaker. Playback ownership is unavailable. The display expires each observation independently. During Explore, Pi telemetry distinguishes suspected stalls, verified recovery, forward progress without verified recovery, and exhausted attempts. Missing or stale evidence reduces initiative. Sentry and Explore can keep using their configured modes, voices, and gesture paths. Cognitive greetings, jokes, quips, scene comments, and recovery speech share an initiative budget. Cognitive vision quips require a meaningful change and use the existing quip interval and local model. Ordinary conversation and routine policy decisions make no extra model calls.

### Configuration

Set these options in the existing Mac `~/meccanoid-brain-v2/brain.env`. Brain process environment values take precedence. Sentry reads the same master setting. Settings take effect upon the approved service start.

| Setting | Default | Effect |
|---|---|---|
| `COGNITIVE_CORE` | `0` | Set to `1` to enable the Core. |
| `COGNITIVE_AUTONOMY` | `1` | Set to `0` for conversation, memory, and display without Cognitive Core speech. |
| `COGNITIVE_HUMOR`, `COGNITIVE_SARCASM`, `COGNITIVE_CURIOSITY`, `COGNITIVE_TALKATIVENESS`, `COGNITIVE_INITIATIVE`, `COGNITIVE_FRIENDLINESS` | `75`, `65`, `80`, `35`, `60`, `85` | Personality levels on a 0–100 scale. Initiative and talkativeness scale the shared budget. Zero initiative silences Cognitive Core offers. |
| `COGNITIVE_COOLDOWN_S`, `COGNITIVE_BUDGET_PER_2_MIN`, `COGNITIVE_QUIET_AFTER_S` | `30`, `4`, `300` | Minimum seconds between attempts at the same behavior, upper bound on attempts per 120 seconds, and inactivity threshold for optional jokes and commentary. |
| `COGNITIVE_MEMORY`, `COGNITIVE_EPISODES` | `1`, `1` | Turn off all persistent memory or just automatic recording of selected Explore outcomes. Existing data stays on disk. |
| `COGNITIVE_MEMORY_PATH` | `~/Library/Application Support/Meccanoid/cognitive-memory.sqlite3` | Private Mac SQLite file outside the repository and deployed runtime. Use an absolute path for an override. |
| `COGNITIVE_SELF_KNOWLEDGE` | Built-in robot name, capabilities, and limits | Optional replacement, at most 280 characters. A new value replaces the previous configured record. |
| `COGNITIVE_VOICE` | `af_heart` | Fallback voice when an event has no selected voice. |

Use the existing `INTERACTION_DIRECTOR=1`, speech token, HA player, and Assist configuration for initiative. The Mac advertises telemetry through the same `/settings` read Explorer already makes. The Pi uses the existing speech token for events. Autonomous reactions can still appear on the display if the Director is unavailable. A handoff to the Director does not count as speaking. See the established voice configuration. [Interaction Director](#interaction-director)

Example conversation commands include “Remember that the house tea is mint,” “What do you remember about tea?”, “Correct memory 2 to the house tea is ginger,” and “Forget memory 2.” Use the ID returned by saving or recalling. “Recall memories” lists the three most recently updated shared records. Current voice and chat inputs teach shared facts. Household callers with Brain access can recall, correct, or delete those facts. A recognized face is never used to attribute a statement. Episodic storage holds only verified recovery and exhausted-recovery outcomes. It retains up to 100 and records each type at most once in six hours while a matching record exists. Raw media, face embeddings, and conversation transcripts stay outside persistent memory.

### Brain interfaces

- `GET /expression` on port 8775 returns a versioned JSON object with activity, emotion, intensity (0–1), a generic attention target, optional normalized gaze, and Unix-second observation and expiry timestamps. Gaze is null when unavailable, and its unknown axis can be null. Display clients should return to neutral after expiry or connection loss. Access is read-only and LAN-local. The payload contains no names, memory, or raw sensor values.
- `GET /cognitive/status` uses the existing Brain bearer and reports activity, personality, per-source freshness, memory counts, navigation outcome, and recent behavior decisions. A null count means the store is disabled or unavailable. Stale or missing sources are reported separately.
- Sentry observation ingress is Mac loopback only. Explorer observation ingress uses the existing speech-only token and accepts only allowlisted event information. Both use bounded observation ages.

### Combined rollout and rollback

After independent ChatGPT review and Stacey's approval, have the Grok Bot assistant deploy both changes in the same run while the robot is idle. Put `COGNITIVE_CORE=1` in the Mac `brain.env` before the approved rollout so Brain and Sentry read it on their first start. Keep the existing Director credentials. Intelligent Exploration and Dell motion default on in their respective service environments. Run the ordinary deploy dry run, inspect the plan, then run the approved deploy and health checks. From the pre-#81 runtime the combined diff targets Mac depth, Sentry, and Brain and Pi Explorer. The plan does not require changes to HA or a motion-safety restart. Check `/expression`, authenticated `/cognitive/status`, and the ordinary read-only service health endpoints while idle. Neither feature needs a movement test as part of this rollout. [Deployment guide](../howto/deploy-a-change.md) · [Intelligent Exploration settings](cameras.md#intelligent-exploration)

To disable Cognitive Core, set `COGNITIVE_CORE=0` and use the approved Brain and Sentry restart procedure. Explorer drops telemetry when the next settings read omits the capability. To revert Intelligent Exploration behavior as well, set `INTELLIGENT_EXPLORE=0` in the Explorer service environment and `DELL_MOTION=0` in the Mac depth service environment before the approved restarts. For code rollback, use the combined rollout's timestamped backups through the standard rollback procedure. Keep the SQLite file in place to preserve memory across either rollback. [Rollback guide](../howto/rollback.md)

## Backups and rollback
- Deploy saves `<file>.bak-<YYYYMMDD-HHMM>-<shortsha>` next to each replaced file. The same command from my-windows-pc updates this directory over ssh.
- `~/backups/meccanoid-brain-v1-2026-10-30.tgz` (has face data, stays on the Mac).
- Remove depth: `launchctl bootout gui/$(id -u)/com.barnettlabs.meccanoid-depth`, then delete its plist.
- See [rollback](../howto/rollback.md).

[Arm voice commands, pending Sentry greetings, and face diagnostics](../howto/reliability-interaction.md).
