> **Public snapshot.** This is a public snapshot of a hobby robot project (a classic Meccanoid called Meccy). Local addresses, host names and secrets are placeholders here: they live in env files on each device, never in git. See [`.env.example`](.env.example) for the variable names and fake example values.

# meccanoid-brain

Code and scripts for Stacey's Meccanoid robot, **Brain v2.1**. Released under the [MIT License](LICENSE).

> Long-form design docs, PDFs and marker sheets are kept outside this repo. This repo holds the **code**, the **service files** and the **how-to docs**.

## Overview
The robot is split across a few machines on the home LAN:

- **Pi 5** rides on the robot. It owns the Nano serial port through `motion-safety`, streams the camera and runs the explore behavior.
- **Mac** is the brain. It runs the conversation agent, sentry, the depth hint, the heartbeat sender, the Home Assistant publisher and the 3D viewer.
- **my-windows-pc** is the admin workstation. It deploys Pi code over `ssh pi5` and runs status and test checks.
- **Home Assistant** handles voice pipelines, dashboard buttons and sensors.
- **Arduino Nano** drives the Meccanoid servos and wheels and reads the sonar.

## Architecture
The longer description, including how ChatGPT and Codex work against this repo, is in [ARCHITECTURE.md](ARCHITECTURE.md).

```mermaid
flowchart LR
  subgraph PI["Pi 5 (<pi-ip>)"]
    MS["motion-safety<br/>:8780 HTTP / :8781 UDP"]
    EX["explorer.py"]
    CAM["cam_server<br/>:8770 /stream.mjpg"]
  end
  NANO["Arduino Nano<br/>servos, wheels, sonar"]
  subgraph MAC["Mac brain (<mac-ip>)"]
    BR["brain_v2 :8775"]
    SE["sentry.py"]
    DP["depth_steer :8790 (LAN only)"]
    HB["hb_sender"]
    SP["state_pub"]
    V3["view3d (on demand)"]
  end
  HA["Home Assistant<br/><ha-ip>:8123"]
  WIN["my-windows-pc<br/>deploy / test / status"]
  MS -- USB serial --> NANO
  EX -- /drive --> MS
  EX -- hint --> DP
  CAM -- MJPEG --> SE & DP & V3
  HB -- heartbeat 1/s --> MS
  BR -- tools --> MS
  SE -- commands --> MS
  SP -- reads /state --> MS
  SP -- sensors --> HA
  HA -- Assist pipeline --> BR
  WIN -- ssh pi5 / scp --> PI
```

## Repo layout
```
.
├── mac/                 Mac brain code + LaunchAgent plists  -> ~/meccanoid-brain-v2/
├── pi/                  Pi 5 code                             -> ~/safety/
├── ha/                  Home Assistant helpers (run from the Mac)
│   └── systemd/         systemd *user* units                  -> ~/.config/systemd/user/
├── scripts/
│   ├── mac/             deploy.sh  test.sh  status.sh
│   └── win/             deploy.ps1 test.ps1 status.ps1
├── docs/
│   ├── devices/         one page per device (pi5, mac, my-windows-pc, nano, home-assistant)
│   ├── howto/           step-by-step guides
│   ├── decisions/       design decision records (ADRs)
│   └── scripts.md       table of every script and app
├── ARCHITECTURE.md      current system and design rules
├── AGENTS.md            shared agent working agreement
├── .env.example         env var NAMES only, never values
├── CHANGELOG.md  CONTRIBUTING.md  SECURITY.md
```

## Quick start
Every script prints a short summary. **Test and status are read-only and never move the robot.**

| Task | Mac (`~/src/meccanoid-brain`) | my-windows-pc (`%USERPROFILE%\meccanoid\repo`) |
|---|---|---|
| Status | `scripts/mac/status.sh` | `powershell -File scripts\win\status.ps1` |
| Dry test | `scripts/mac/test.sh` | `powershell -File scripts\win\test.ps1` |
| Deploy | `scripts/mac/deploy.sh` (Pi, Mac, and HA) | `powershell -File scripts\win\deploy.ps1` (Pi, Mac, and HA) |

Deploy does `git fetch`, checks out `main`, and copies only the live files that differ between each device's `.deployed` sha and `origin/main`. The bytes are `git show` (LF), not the Windows checkout. It restarts only the services those files belong to. See [docs/howto/deploy-a-change.md](docs/howto/deploy-a-change.md).

## Safety rules
These rules hold for every change.
- **motion-safety has final authority.** It's the only program that opens the Nano port, and every motion goes through it.
- **STOP** (`/stop`) goes directly to Pi motion-safety and needs no token. It requests zero drive and normal `SAFE_IDLE`. The separate `/estop` path requests `ESTOP`. The 0.12 s software ramp cap leaves end-to-end stopping time unmeasured. [STOP and ESTOP review](ARCHITECTURE.md#december-2026-safety-review)
- **Heartbeat:** the Mac sends HMAC-signed beats to UDP :8781 every 3 s. At 4 s without a beat it logs a warning (no power cut), and at 5 s it trips. Recovery takes 3 good beats plus a token-authorized `/go`.
- **Sonar:** a fresh close reading tells the explorer to back up and turn. It does not zero a forward command by itself. A missing reading is ignored.
- **Time caps:** explore and sentry 3600 s. The roast default is 600 s; the live value is set in the Pi's env (see [pi5.md](docs/devices/pi5.md)).
- Commands run immediately, with no confirmation prompts. Don't remove STOP, the heartbeat, sonar or the caps.
- The depth hint is **advisory only**. It never bypasses motion-safety.

## Ports
| Port | Device | Service | Exposure |
|---|---|---|---|
| 8765 | Mac | v1 brain (legacy, **not managed here, do not disturb**) | LAN |
| 8766 | Mac | v1 (legacy, do not disturb), whisper server | localhost only (127.0.0.1) |
| 8770 | Pi 5 | cam_server, head cam (Logitech C930e): `/stream.mjpg` (15 fps), `/snap.jpg`, `/pihealth` (read-only Pi health JSON) | LAN only |
| 8771 | Pi 5 | cam_server, chest cam (Dell WB3023, `meccanoid-cam-floor`): `/snap.jpg`, `/stream.mjpg` | LAN only |
| 8775 | Mac | brain_v2 (OpenAI-compatible agent for HA Assist) | LAN, bearer token |
| 8780 | Pi 5 | motion-safety HTTP | LAN, token for writes |
| 8781 | Pi 5 | motion-safety UDP heartbeat | LAN, HMAC |
| 8790 | Mac | depth hint `/hint`, `/wake`, floor + obstacle hint `/floor_hint` (Dell chest cam), debug view `/floor_view.mjpg`, motion check `/motion` | **LAN only, no auth, never port-forward** |
| 8123 | HA (<ha-ip>) | Home Assistant | LAN |

Nothing here is exposed to the internet.

## Docs
- [Architecture](ARCHITECTURE.md) · [Decision records](docs/decisions/README.md) · [Agent instructions](AGENTS.md)
- Devices: [Pi 5](docs/devices/pi5.md) · [Mac](docs/devices/mac.md) · [my-windows-pc](docs/devices/my-windows-pc.md) · [Nano](docs/devices/nano.md) · [Home Assistant](docs/devices/home-assistant.md)
- [Scripts and apps](docs/scripts.md)
- How-tos: [deploy](docs/howto/deploy-a-change.md) · [status](docs/howto/check-status.md) · [rollback](docs/howto/rollback.md) · [Pi 5 address](docs/howto/pi5-address.md) · [secrets/env](docs/howto/add-secrets-env.md) · [restart a service](docs/howto/restart-a-service.md) · [git basics](docs/howto/git-basics.md) · [chat commands](docs/howto/chat-commands.md) · [Mode settings](docs/howto/mode-settings.md) · [test sonar](docs/howto/test-sonar.md)
- [CHANGELOG](CHANGELOG.md) · [CONTRIBUTING](CONTRIBUTING.md) · [SECURITY](SECURITY.md)
