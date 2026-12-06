# Pi 5 address (<pi-ip>)

On 2026-11-06 (America/Chicago) the Pi 5 DHCP reservation moved from **<old-pi-ip>** to **<pi-ip>**. Tracked defaults, status scripts, and these docs use the new address. Env files and `~/.ssh/config` on the Mac and my-windows-pc are updated on those machines and are not in git. This page does not deploy, restart, or move the robot. v1 on the Mac (8765/8766) is unchanged.

Do this only while the robot is idle. Use GET requests. Do not POST `/drive`, `/mode`, `/go`, `/arm`, or `/shutdown`.

## 1. Compare the SSH host key with the old address

The Pi's host key should be the same key already stored for `<old-pi-ip>`. Before changing the `pi5` alias, compare the stored fingerprint with a fresh scan of `<pi-ip>`.

Mac:

```bash
ssh-keygen -l -f ~/.ssh/known_hosts -F <old-pi-ip>
ssh-keyscan -t ed25519,ecdsa,rsa <pi-ip> > /tmp/pi5-new.keys
ssh-keygen -lf /tmp/pi5-new.keys
rm -f /tmp/pi5-new.keys
```

my-windows-pc:

```powershell
ssh-keygen -l -f $env:USERPROFILE\.ssh\known_hosts -F <old-pi-ip>
ssh-keyscan -t ed25519,ecdsa,rsa <pi-ip> | Out-File -Encoding ascii $env:TEMP\pi5-new.keys
ssh-keygen -lf $env:TEMP\pi5-new.keys
Remove-Item $env:TEMP\pi5-new.keys
```

Compare the key type and SHA256 fingerprint. They must match. `-F` still finds a hashed `known_hosts` line. If they do not match, stop and do not edit `known_hosts` or `~/.ssh/config`.

When they match, set the alias to `admin@<pi-ip>` and accept that key. After `ssh pi5` works, remove the stale line: `ssh-keygen -R <old-pi-ip>`.

## 2. Idle, non-motion checks

```bash
curl -s http://<pi-ip>:8780/state
curl -s http://<pi-ip>:8770/stats
curl -s -o /dev/null -m 3 -w "%{http_code}\n" http://<pi-ip>:8770/stream.mjpg
```

`/state` is read-only and needs no token. Continue only when all of these are true:

- `state` is `SAFE_IDLE`
- `mode` is `idle`
- `armed` is false
- `drive_sent` is `[0, 0]`

If any of those differ, stop and tell Stacey. Do not send a drive or mode command to "fix" it. `scripts/mac/status.sh` and `scripts/win/status.ps1` only check ports. They do not move the robot. Leave Mac v1 (`127.0.0.1:8765` and `:8766`) alone.

## 3. Home Assistant reads

HA is `http://<ha-ip>:8123`. Read these with the existing token on the Mac. Do not print the token, and do not press dashboard scripts or the chat box during the check.

| Read | Expect while idle |
|---|---|
| `GET /api/states/sensor.meccanoid_safety_state` | `SAFE_IDLE`, same as Pi `:8780/state` |
| `GET /api/states/sensor.meccanoid_mode` | `idle` |
| `GET /api/states/sensor.meccanoid_heartbeat_age` | a number, or unavailable if `state_pub` has not picked up the new URL yet |
| `GET /api/states/binary_sensor.meccanoid_heartbeat_ok` | `on` once UDP `:8781` beats arrive; `off` is a failed check, not a reason to drive |
| `GET /api/states/sensor.meccanoid_camera_clients` | from `GET http://<pi-ip>:8770/stats` |
| `GET http://<mac-ip>:8775/settings` | brain settings (Mac address, unchanged) |
| `GET http://<mac-ip>:8790/health` | depth hint health (advisory, no motion) |

`state_pub` fills the `sensor.meccanoid_*` rows from `SAFETY_STATE_URL` and `CAM_STATS_URL`. Until those env values (or the new code defaults) point at `<pi-ip>`, the HA sensors can stay on the old address or go `unavailable`.

## Cutover

Code uses `<pi-ip>` only when the env value is missing. On the Mac, set the same host in the mode-600 files (not in git):

- `hb.env`: `PI_HOST=<pi-ip>` (heartbeat UDP `:8781`, port unchanged)
- `brain.env` / `sentry.env`: `SAFETY_URL`, `SNAP_URL`, `STREAM_URL` if they are set
- `ha_pub.env`: `SAFETY_STATE_URL=http://<pi-ip>:8780/state`, `CAM_STATS_URL=http://<pi-ip>:8770/stats` if they are set
- Home Assistant camera `camera.meccanoid`: `mjpeg_url` and `still_image_url` to `http://<pi-ip>:8770/stream.mjpg` and `http://<pi-ip>:8770/snap.jpg` (done 2026-11-06). The voice satellite host was not rechecked through the API; do not assume that stored host is `.16`.

Then restart only the LaunchAgents that read those files (`hb`, `state-pub`, `brain-v2`, `sentry`, `depth`). Do not restart `motion-safety` for an address change. my-windows-pc keeps deploying with `ssh pi5` after the alias and host key match.

## Roll back to <old-pi-ip>

1. Confirm `ssh-keygen -l -f ~/.ssh/known_hosts -F <old-pi-ip>` still shows the Pi key, or scan `<old-pi-ip>` and compare it with the key you accepted for `<pi-ip>`. Fingerprints must match before you point the alias back.
2. Put `<old-pi-ip>` back in the env keys listed above and in the `pi5` SSH alias.
3. `git revert` the address commit and push. On the Mac, `scripts/mac/deploy.sh` updates the Mac code only. Do not run the my-windows-pc Pi deploy for an address rollback.
4. Repeat the idle checks against `http://<old-pi-ip>:8780/state` and the same HA sensors. `drive_sent` must still be `[0, 0]`.
5. Other code rollback stays in [rollback](rollback.md).
