# Scripts and apps

| File | Runs on | Started by | Purpose |
|---|---|---|---|
| `mac/brain_v2.py` | Mac | LaunchAgent brain-v2 | Conversation agent for HA Assist (:8775) |
| `mac/sentry.py` | Mac | LaunchAgent sentry | Sentry mode |
| `mac/camstream.py` | Mac | imported | MJPEG reader (`USE_STREAM=0` disables) |
| `mac/gestures.py` | Mac | imported | Arm gestures |
| `mac/roast.py` | Mac | imported | Roast-mode lines |
| `mac/depth_core.py` | Mac | imported | Depth Anything V2 Small on MPS |
| `mac/depth_steer.py` | Mac | LaunchAgent depth | Advisory depth hint and floor hint on :8790 |
| `mac/floor_hint.py` | Mac | imported | Wood/carpet labels for the floor hint |
| `mac/motion_check.py` | Mac | imported | Shadow optical-flow motion check (`/motion`), never steers |
| `mac/view3d.py` | Mac | Desktop launcher | Live Open3D view (default 1600×1000 points; `--width`/`--height` or `VIEW3D_WIDTH`/`VIEW3D_HEIGHT`) |
| `mac/hb_sender.py` | Mac | LaunchAgent hb | Heartbeat to Pi :8781 |
| `mac/state_pub.py` | Mac | LaunchAgent state-pub | Robot state to HA sensors |
| `mac/*.plist` | Mac | launchd | LaunchAgent definitions |
| `pi/safety.py` | Pi 5 | user unit motion-safety | Final motion authority (:8780/:8781) |
| `pi/limits.py` | Pi 5 | imported | Arm limits |
| `pi/explorer.py` | Pi 5 | user unit meccanoid-explorer (enabled on the Pi 2026-11-06 by the owner, no wheels-up test recorded) | Explore behavior |
| `pi/p2test.py` | Pi 5 | manual | Phase 2 dry test client |
| `pi/p2hw.py` | Pi 5 | manual | Phase 2 hardware tests (**moves hardware**) |
| `ha/chat_setup.py` | Mac (brain venv) | manual, one-time | Creates the HA Robot dashboard chat box, send script and Enter automation |
| `ha/settings_setup.py` | Mac (brain venv, from `~/meccanoid-brain-v2/ha_tools`) | manual, rerunnable | Creates the settings helpers and the four Settings cards; backs up the dashboard first |
| `mac/settings.py` | Mac | imported by sentry, roast, brain | One settings read when a mode starts. Defaults if HA is down. No cache |
| `ha/ws.py` | Mac | imported | Small Home Assistant websocket helper used by `chat_setup.py` |
| `pi/systemd/*.service` | Pi 5 | systemd --user | motion-safety, meccanoid-explorer, meccanoid-cam |
| `scripts/mac/status.sh` | Mac | manual | Service and port status, plus Pi `systemctl --user is-active` (Pi default `<pi-ip>`, override `PI_IP`) |
| `scripts/mac/test.sh` | Mac | manual | Deploy unit tests, dry compile, plist lint, env perms, floor hint |
| `scripts/mac/deploy.sh` | Mac | manual | One-step deploy of Pi, Mac, and HA from `git show` (LF) |
| `scripts/win/status.ps1` | my-windows-pc | manual | LAN ports and HTTP checks (Pi `<pi-ip>`, Mac `<mac-ip>`), plus Pi user units |
| `scripts/win/test.ps1` | my-windows-pc | manual | Deploy unit tests, then a read-only Pi compile |
| `scripts/win/deploy.ps1` | my-windows-pc | manual | One-step deploy of Pi, Mac, and HA. Does not hash the CRLF checkout |
| `scripts/win/sonar-test.ps1` | my-windows-pc | manual | Live sonar printout. Does not move the wheels. See [test sonar](howto/test-sonar.md) |
| `scripts/mac/sonar-test.sh` | Mac | manual | Same live sonar printout |

The [unified offline run analyzer](evaluations/post-reliability-runs-2026-12-01.md#reproduce-with-local-captures) reads local captures and emits a sanitized report.
