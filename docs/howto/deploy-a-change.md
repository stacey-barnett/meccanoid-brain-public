# Deploy a change

One command installs whatever `main` changed since the last deploy. It works from my-windows-pc or from the Mac. It does not use the Windows working tree (that checkout is CRLF). It sends the bytes from `git show`, which are LF, then checks sha256 on the device.

**my-windows-pc** (PowerShell, repo `C:\Users\YOUR_USER\meccanoid\repo`):

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File C:\Users\YOUR_USER\meccanoid\repo\scripts\win\deploy.ps1
```

**Mac** (repo `~/src/meccanoid-brain`):

```bash
~/src/meccanoid-brain/scripts/mac/deploy.sh
```

What it does:

1. `git fetch` and, unless you passed `--dry-run`, check out `main` and fast-forward.
2. Read `~/safety/.deployed` on the Pi, `~/meccanoid-brain-v2/.deployed` on the Mac, and `.deployed` in the HA config dir. The range is that sha through `origin/main`. Pass `FROM_SHA` and optionally `TO_SHA` to override. If a device has no `.deployed` file yet, that device gets every live file.
3. `git diff --name-status FROM TO` picks the live files. The map is one table in `scripts/deploy_plan.py`.
4. Copy with `git show TO:path` over one ssh per device. Each replaced file is saved as `<file>.bak-<YYYYMMDD-HHMM>-<shortsha>` first. `~/safety/secrets.env` is never touched.
5. sha256 on the device must match the git blob. A miss restores that file from the backup and stops before a restart.
6. Restart only the services those files belong to.
   - Pi, as user `admin` over `ssh pi5`: `systemctl --user restart meccanoid-explorer` for explorer.py, follow_steer.py, and trim_cal.py. `safety.py` and `limits.py` restart `motion-safety`. `cam_server.py` restarts `meccanoid-cam`.
   - Restarting **motion-safety comes up idle/ready** with wheels stopped. The robot will not drive until a new command. The summary prints that warning.
   - Mac: `launchctl kickstart -k gui/$(id -u)/<label>`. A changed plist is loaded with bootout and bootstrap, because kickstart does not reread a plist.
7. Health: Pi `systemctl --user is-active` for each unit that restarted. Mac `GET :8765/health`, `:8775/settings`, and `:8790/floor_hint` must be 200 when a Mac service restarted.
8. Print a JSON summary (targets, files, hashes, services, health, rollback command) and write the new sha to `.deployed` on each device that succeeded.

Home Assistant runs only when something under `ha/` changed, or `mac/settings.py` changed. Before `settings_setup.py` runs, deploy copies `mac/settings.py` from that commit into the config dir and keeps a timestamped backup. On my-windows-pc the dir is `C:\Users\YOUR_USER\meccanoid\ha-config` and the interpreter is `C:\Users\YOUR_USER\meccanoid\ha-config\.venv\Scripts\python.exe`. `settings_setup.py` imports `settings` from `MECCANOID_CONFIG_DIR`. A stale copy there skips new helpers (that is how `explore_steer` was missed). The setup script backs up the Robot dashboard itself before it saves. It does not print tokens. Reruns leave one map picture card.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File C:\Users\YOUR_USER\meccanoid\repo\scripts\win\deploy.ps1 --dry-run
```

```bash
~/src/meccanoid-brain/scripts/mac/deploy.sh --dry-run
~/src/meccanoid-brain/scripts/mac/deploy.sh rollback
```

`--dry-run` prints the plan and does not write. `rollback` restores the newest `.bak-<date>-<sha>` set on each device and restarts those services. The `.bak` files stay. Any failure exits non-zero and leaves the backups in place.

Identical bytes already on the device are not rewritten, and that service is not restarted.

Unit files in `pi/systemd/` are not installed. Copy a changed unit to `~/.config/systemd/user/` and run `systemctl --user daemon-reload`.

`p2hw.py` is copied and not started. It moves hardware. Run it only with Stacey present, wheels up first.

After a code deploy, run the dry tests ([check status](check-status.md)). Motion tests only with Stacey present.
