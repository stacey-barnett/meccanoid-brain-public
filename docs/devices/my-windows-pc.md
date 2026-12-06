# my-windows-pc (admin workstation)

| | |
|---|---|
| Role | Admin box. Deploys Pi code and runs status and test checks. The garage relay script is only on this PC (see below) and is not in this repo |
| OS | Windows 11 26H2 (build 10.0.26300) |
| IP | <pc-ip> (DHCP) |
| Repo clone | `%USERPROFILE%\meccanoid\repo` (read-only deploy key) |

## Scripts
| Script | Purpose | How |
|---|---|---|
| `scripts\win\status.ps1` | Ports, Mac health HTTP, and Pi `systemctl --user is-active` | manual, read-only |
| `scripts\win\test.ps1` | Deploy unit tests, then compile Pi `~/safety/*.py` over ssh. No motion | manual, read-only |
| `scripts\win\deploy.ps1` | One command: pull `main`, copy LF `git show` bytes to the Pi and the Mac, refresh HA `settings.py`, restart only the affected user units and LaunchAgents | manual |

Run with `powershell -NoProfile -ExecutionPolicy Bypass -File <script>`.

## Changes from defaults
- OpenSSH client config alias `pi5` → `admin@<pi-ip>` with key auth (`~/.ssh/config`). Compare the host key with the previous address before editing it ([Pi 5 address](../howto/pi5-address.md)).
- Git for Windows with a read-only deploy key for this repo.
- `%USERPROFILE%\garage\garage.ps1` pulses the OpenSprinkler garage relay. It lives only on my-windows-pc. Do not add it to this repo.
- The git clone at `%USERPROFILE%\meccanoid\repo` can lag the wrappers in `%USERPROFILE%\meccanoid\`. On 2026-11-09 the clone's `scripts\win\status.ps1` still had Pi `<old-pi-ip>`, while `%USERPROFILE%\meccanoid\status.ps1` already used `<pi-ip>`. Pull this branch into the clone before trusting the copy inside it.

## Logs
The scripts print to the console only.
