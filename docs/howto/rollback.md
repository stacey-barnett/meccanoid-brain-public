# Roll back

**One command** (newest `.bak-<YYYYMMDD-HHMM>-<shortsha>` set on the Pi, the Mac, and the HA config dir, then restart what that set touches):

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File C:\Users\YOUR_USER\meccanoid\repo\scripts\win\deploy.ps1 rollback
```

```bash
~/src/meccanoid-brain/scripts/mac/deploy.sh rollback
```

The backup files are left in place. Add `--dry-run` to list them without copying.

**One file on the Mac:** `cp ~/meccanoid-brain-v2/<file>.bak-<time>-<sha> ~/meccanoid-brain-v2/<file>`, then [restart its service](restart-a-service.md).

**Pi, one file:** `ssh pi5 'cp ~/safety/<file>.bak-<time>-<sha> ~/safety/<file> && systemctl --user restart motion-safety'`. Check the backup exists before the `cp`. Restarting motion-safety comes up idle/ready with wheels stopped. Use `meccanoid-explorer` instead when the file is explorer.py, follow_steer.py, or trim_cal.py.

**In git:** `git revert <commit>` then `git push`, then deploy. This keeps history (never force-push `main`).

**Turn features off without a code change:**
- Depth hint on the Pi: set `DEPTH_HINT=0`.
- Stream in sentry: set `USE_STREAM=0`.
- Remove the depth service: `launchctl bootout gui/$(id -u)/com.barnettlabs.meccanoid-depth`, then delete `~/Library/LaunchAgents/com.barnettlabs.meccanoid-depth.plist`.

**Pi address:** reservation moves are in [Pi 5 address](pi5-address.md). Revert that commit to put the tracked defaults back on the previous address. Do not restart motion-safety only to change an IP.

**Dashboard:** `settings_setup.py` writes `robot-dashboard.bak-<stamp>-settings.json` in the HA config dir before it saves. Restore that JSON with `lovelace/config/save` if a settings rebuild should be undone. Helpers can stay.

## Floor hint v2 off without a code rollback (2026-11-16)
On the Mac, add `<key>FLOOR_V2</key><string>0</string>` inside `EnvironmentVariables` in `~/Library/LaunchAgents/com.barnettlabs.meccanoid-depth.plist`, then `launchctl bootout gui/$(id -u)/com.barnettlabs.meccanoid-depth` and `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.barnettlabs.meccanoid-depth.plist`. `/floor_hint` then reports `"floor_v": 1`. `FLOOR_VIEW=0` the same way turns off `/floor_view.mjpg`, and `MOTION_CHECK=0` turns off the shadow motion check (`/motion` then reports `enabled: false`). Remove the key to go back. A later deploy that changes the repo plist overwrites this edit.
