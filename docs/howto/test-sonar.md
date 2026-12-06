# Test sonar (wheels stay still)

Watch the range while Explore is off. This does not arm the robot and does not send a drive command.

1. `motion-safety` must be running on the Pi. Explorer can be stopped.
2. Put the Pi motion-safety token in `SAFETY_BEARER_TOKEN` for this window only. Do not paste it into the script or into git.
3. On my-windows-pc:

```powershell
powershell -File scripts\win\sonar-test.ps1
powershell -File scripts\win\sonar-test.ps1 -Pi <pi-ip> -Seconds 60
```

On the Mac:

```bash
SAFETY_BEARER_TOKEN=... scripts/mac/sonar-test.sh 60 <pi-ip>
```

`-Seconds` (or the first bash argument) is how long to watch. The longest grant is 600 seconds. The script renews the grant so the poller stays on, and it turns the watch off when the time ends or you press Ctrl+C.

Each line is the time, the distance, how old the reading is, and a bar from 0 to 200 cm.

- **BACKUP** is under 20 cm (`EXPLORE_BACK_CM`). Explore backs up until the preferred floor is ahead again, and never longer than the Reverse time slider. From 20 to 45 cm it arcs, unless Steer strength is 0.
- **CLOSE** is under 45 cm (`EXPLORE_TURN_CM`). That is where steering starts.
- **NO READING** means the Pi has no range, or the last range is older than 800 ms.

`drive_sent` staying `[0, 0]` is the check that the wheels were not commanded. If a line ends with `WHEELS`, something else sent a drive command; this script does not.
