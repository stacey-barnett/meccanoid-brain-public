# Check status (read-only)
- Mac: `scripts/mac/status.sh` shows each LaunchAgent's pid and exit code, `:8765/health`, `:8775/settings`, `:8790/floor_hint`, the Pi `:8770` snap, and Pi `systemctl --user is-active`. `scripts/mac/test.sh` ends in `TEST PASS (dry)` or `TEST FAIL`.
- my-windows-pc: `scripts\win\status.ps1` (ports, those HTTP checks, Pi user units) and `scripts\win\test.ps1` (deploy unit tests, then Pi compile).
- Pi directly: `ssh pi5 'systemctl --user status motion-safety meccanoid-cam meccanoid-explorer --no-pager'` and `curl http://<pi-ip>:8780/state`. For the address move, that `/state` read should be idle (`SAFE_IDLE`, `mode` `idle`, `armed` false, `drive_sent` `[0, 0]`). See [Pi 5 address](pi5-address.md).
- Logs: `tail -n 50 ~/meccanoid-brain-v2/<name>.log` on the Mac, `tail -n 50 ~/safety/safety.log` on the Pi.
