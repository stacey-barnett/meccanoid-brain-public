# Home Assistant (<ha-ip>:8123)

Robot dashboard: `robot-meccanoid` (title "Robot"). The STOP buttons post `/stop` straight
to Pi motion-safety first (`rest_command.meccanoid_stop` → `http://<pi-ip>:8780/stop`).
They then send `stop` to the Meccanoid agent (brain_v2 on the Mac, :8775) with
`continue_on_error`, so a dead Mac does not block STOP. Other mode buttons and the chat
box still call `conversation.process` with agent `conversation.extended_openai_conversation`.

| Entity | Purpose |
|---|---|
| `script.meccanoid_stop` / `script.meccanoid_say_stop` | Dashboard STOP. Posts Pi `/stop` first (`rest_command.meccanoid_stop`), then the brain with `continue_on_error`. |
| `script.meccanoid_explore/sentry/roast/shutdown/reboot` | Other dashboard buttons. Reboot sits next to Shut down robot and asks for confirmation first. |
| `script.meccanoid_calibrate_trim` | Calibrate trim. The Pi writes the slider only if the run settles within 10 of the start |
| `input_text.meccanoid_command` | Chat command box (UI helper) |
| `input_text.meccanoid_last_reply` | Last command and brain reply (255 chars) |
| `script.meccanoid_chat_send` | Sends the box text to the brain, clears the box, stores the reply |
| `automation.meccanoid_chat_send_on_enter` | Runs the script when the box changes (press Enter) |

Changes from defaults: the chat card is card 4 on the Robot view. Text matching shutdown/power off/reboot/halt is
blocked in HA until you type exactly `confirm shutdown`. Setup is reproducible with `ha/chat_setup.py` (run on the Mac
with the brain venv; reads the token from `ha_pub.env`, never prints it).

The **Floor camera (Dell)** card sits right under the head cam card. It shows `camera.meccanoid_floor`, an MJPEG camera (title "Meccanoid floor") on the Pi's Dell feed at `http://<pi-ip>:8771/stream.mjpg`. `ha/settings_setup.py` adds the camera once (found again by title) and keeps exactly one card. Added 2026-11-19.

The picture card on the Robot dashboard points at `http://<mac-ip>:8775/map.png`. `ha/settings_setup.py` removes every existing picture card whose image contains `map.png` before it adds one, so a rerun stays at one card.

On 2026-11-06 the Home Assistant camera `camera.meccanoid` still had its picture URLs on `<old-pi-ip>`. Those options were changed to the Pi at `<pi-ip>`: stream `http://<pi-ip>:8770/stream.mjpg` and still image `http://<pi-ip>:8770/snap.jpg`.

## Mac HAOS VM workstream paused

Stacey paused the dedicated Mac VM workstream on December 1, 2026. The last verifiable artifact is the open portability assessment on `codex/portability-assessment` at `0ea623f`. It recommends a robot-only ARM64 HAOS VM for the offline travel setup and inventories the current dependencies. VM provisioning, migration, and a validated guest were unconfirmed in the available evidence. Portability assessment PR #66

Keep the assessment branch and existing HA setup, voice, dashboard, and scoped Assist patch material in place. The Mac VM proposal is independent of the existing household HA installation and the November 24 deployed Assist retry patch. [Tracked HA setup scripts](../scripts.md) · [Assist rollout record](../howto/reliability-interaction.md#assist-retry-guard)

**Exact continuation point.** Resume only after Stacey reopens the workstream. Start at “Untracked inputs to recover before provisioning” in the pinned assessment. Check for any existing guest or offline artifacts, then inventory a robot-only set of dashboard and helper values, pipeline and entity IDs, integration versions, local model locations, satellite pairing details, and the proposed isolated-LAN topology. Keep credentials, complete configuration exports, VM images, and recordings local. Review the manifest and isolation plan with Stacey before guest provisioning or endpoint changes. The assessment's Mac-local settings provider is a separate proposed code ticket. Pinned continuation inventory

## Pi 5 health (2026-11-16)
`mac/state_pub.py` reads `http://<pi-ip>:8770/pihealth` (cam_server, read-only) every 30 s and posts these. They are state-API entities like the other `sensor.meccanoid_*` rows: fixed ids, no duplicates, back within 30 s of an HA restart, `unavailable` while the Pi is off.

| Entity | Meaning |
|---|---|
| `binary_sensor.meccanoid_pi_undervoltage` | `get_throttled` bit 0 (undervoltage now) |
| `binary_sensor.meccanoid_pi_undervoltage_since_boot` | bit 16 |
| `binary_sensor.meccanoid_pi_throttled` | bit 1, 2 or 3 now (freq capped, throttled, soft temp limit) |
| `binary_sensor.meccanoid_pi_throttled_since_boot` | bit 17, 18 or 19 |
| `sensor.meccanoid_pi_throttled_raw` | raw hex, e.g. `0x0` |
| `sensor.meccanoid_pi_cpu_temp` | °C |
| `sensor.meccanoid_pi_core_volts` | `vcgencmd measure_volts core` |
| `sensor.meccanoid_pi_input_volts` | `vcgencmd pmic_read_adc EXT5V_V` (5 V input) |
| `sensor.meccanoid_pi_load` | 1-min load (5-min in attributes) |
| `sensor.meccanoid_pi_uptime` | hours |

Card: **Pi 5 health** on `robot-meccanoid`, right after the power buttons. Green = no undervoltage since boot, orange = OK now but seen since boot, red = undervoltage now. Placed by `ha/settings_setup.py` (rerunnable, removes its old copy first).

## Robot audio (2026-11-10)
Card **Robot audio** on the Robot dashboard, just before the Settings cards.

| Entity | Options | Default |
|---|---|---|
| `input_select.meccanoid_robot_mic` (Robot mic) | Jabra / Webcam | Webcam |
| `input_select.meccanoid_robot_speaker` (Robot speaker) | Jabra / Bluetooth | Bluetooth |
| `sensor.meccanoid_robot_audio` (Using now) | posted by the Pi | e.g. `mic Webcam, speaker Bluetooth` |

A pick goes straight to the Pi service `meccanoid-audio-select` (websocket subscription, no polling), which restarts the voice satellite on that device in a few seconds. If the picked device is missing (Jabra unplugged, speaker off), it uses the other one and says so in `Using now`; while that fallback is on it checks the Pi's devices every 30 s and switches back when the picked one shows up. The sensor is not stored by HA; the Pi posts it again when it reconnects. Webcam mic sits on the robot head, so it hears best when the robot is stopped. Setup: `ha/audio_setup.py` (rerunnable, keeps current picks).

## Mode settings cards (2026-11-04)
Four cards on the Robot dashboard: **Settings: Explore / Sentry / Roast / General**. A change is picked up when that mode next starts. Explore drive knobs, including floor mode, are picked up at the next Explore cycle.
| Card | Helper (`meccanoid_*`) | Range | Default |
|---|---|---|---|
| Explore | `input_number.meccanoid_explore_speed` | 100–255 | 110 |
| Explore | `input_number.meccanoid_wheel_trim` | -20–20 % | 0 |
| Explore | `input_number.meccanoid_explore_turn_speed` | 100–255 | 120 |
| Explore | `input_number.meccanoid_explore_kick_s` | 0–1.5 s | 0.3 |
| Explore | `input_number.meccanoid_explore_drive_s` | 0.4–120 s | 1.75 |
| Explore | `input_number.meccanoid_explore_rest_s` | 0–60 s | 0.7 |
| Explore | `input_number.meccanoid_explore_back_s` | 0–5 s | 1.5 |
| Explore | `input_number.meccanoid_explore_turn_max_s` | 0.3–2.5 s | 0.9 |
| Explore | `input_number.meccanoid_explore_steer` | 0–100 % | 65 |
| Explore | `input_select.meccanoid_floor_mode` | stay on wood / stay on carpet / ignore | ignore |
| Explore | `input_boolean.meccanoid_explore_jokes` | on/off | off |
| Explore | `input_number.meccanoid_explore_joke_every_s` | 30–600 s | 90 |
| Sentry | `input_boolean.meccanoid_sentry_jokes` | on/off | on |
| Sentry | `input_number.meccanoid_sentry_joke_every_s` | 30–600 s | 60 |
| Sentry | `input_boolean.meccanoid_sentry_gestures` (also roast) | on/off | on |
| Sentry | `input_number.meccanoid_sentry_greet_cooldown_s` | 10–300 s | 30 |
| Roast | `input_boolean.meccanoid_roast_profanity` | on/off | off |
| Roast | `input_number.meccanoid_roast_streak` | 1–10 | 5 |
| Roast | `input_number.meccanoid_roast_gap_s` | 1–10 s | 1.75 |
| Roast | `input_boolean.meccanoid_roast_name_first` | on/off | on |
| Roast | `input_boolean.meccanoid_roast_use_llm` (mistral-nemo:12b) | on/off | on |
| General | `input_select.meccanoid_voice` (Kokoro) | list | af_heart |
| General | `input_boolean.meccanoid_gamepad_drive` | on/off | off |
| Follow | `input_number.meccanoid_follow_speed` | 100–255 | 110 |
| Follow | `input_number.meccanoid_follow_distance` | 40–200 cm | 80 |
| Patrol | `input_number.meccanoid_patrol_s` | 30–600 s | 120 |

How it works: `mac/settings.py` reads these from the HA REST API (ha_pub.env token), clamps each to the range above, and uses
the default if HA is unreachable. The brain serves the clamped values at `GET http://<mac-ip>:8775/settings` (LAN, no secrets);
These sliders are test knobs. Each mode reads them once when that run starts and keeps them until the run ends. See the table in [mode settings](../howto/mode-settings.md). The Pi explorer still reads the drive sliders once at the start of each Explore cycle. It does not poll during the cycle. A negative `wheel_trim` slows the left wheel (the fix for a drift to the right). A positive percent slows the right wheel. Straight drive, backup, and the 255 startup kick are trimmed. Spins are not. The percent goes to motion-safety on `/drive`. A drive with no trim keeps the last percent, or 0 if none has been set. Speeds stay 100–255, drive 0.4–120 s, rest 0–60 s. Drive duration is the whole active window: forward, backup, turn, and wander share it. Rest is the pause after that window. Step stays 0.05 s. 255 is the existing per-wheel clamp in motion-safety, not a measured safe speed; 150–255 has not been tried on the robot. Defaults 1.75 s and 0.7 s are the midpoints of the old random 1–2.5 s burst and 0.4–1 s pause. Obstacle backup (under 20 cm) and turn (under 45 cm) are unchanged. STOP, heartbeat, and run caps are not settings and stay in charge. A fresh close sonar reading backs the explorer up and turns it. It does not zero the wheels by itself. A run cap still ends explore even if the slider is 120 s. Rebuild with `ha/settings_setup.py` (see howto/mode-settings.md). That script updates existing slider min/max without writing the current value, creates Drive duration, Rest duration, and Wheel trim, and puts them on the Robot dashboard card **Settings: Explore**. There is no YAML file to paste.

[Meccanoid Assist retry guard and the scoped rollout](../howto/reliability-interaction.md#assist-retry-guard).
