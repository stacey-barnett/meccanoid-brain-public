# Restart a service
**Mac (LaunchAgents):**
```bash
launchctl kickstart -k gui/$(id -u)/com.barnettlabs.meccanoid-<brain-v2|sentry|depth|hb|state-pub>
launchctl list | grep meccanoid      # pid + last exit
```
Load a new or changed plist: `launchctl bootout gui/$(id -u)/<label>; launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/<label>.plist`.

**Pi (systemd user units):**
```bash
ssh pi5 'systemctl --user restart motion-safety'      # or meccanoid-cam / meccanoid-explorer
ssh pi5 'journalctl --user -u motion-safety -n 30 --no-pager'
```
Restarting motion-safety stops the robot. The owner enabled `meccanoid-explorer` on the Pi on 2026-11-06. No wheels-up test is recorded. Restarting it does not by itself start a drive; explore runs only while motion-safety mode is explore.
