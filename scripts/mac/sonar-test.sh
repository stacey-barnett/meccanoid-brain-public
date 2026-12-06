#!/bin/bash
# Watch live sonar from the Pi. The wheels do not move.
# Usage: SAFETY_BEARER_TOKEN=... scripts/mac/sonar-test.sh [seconds] [pi]
# CLOSE is under 45 cm, BACKUP under 20 cm. Older than 800 ms is NO READING.
# Ctrl+C turns the watch off.
set -u
WATCH=${1:-300}
PI=${2:-${PI_IP:-${PI_HOST:-meccy-pi.local}}}
TOKEN=${SAFETY_BEARER_TOKEN:-}
if [ "$WATCH" -lt 1 ]; then WATCH=1; fi
if [ "$WATCH" -gt 600 ]; then WATCH=600; fi
if [ -z "$TOKEN" ]; then
  echo "Set SAFETY_BEARER_TOKEN to the Pi motion-safety token. The wheels are not touched."
  exit 1
fi
BASE="http://${PI}:8780"
watch_off() { curl -s -m 3 -X POST "$BASE/sonar_watch" -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" -d '{"seconds":0}' >/dev/null || echo "could not turn sonar watch off"; echo "sonar watch off"; }
trap watch_off EXIT
curl -sf -m 3 -X POST "$BASE/sonar_watch" -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" -d "{\"seconds\":$WATCH}" >/dev/null || { echo "could not turn sonar watch on"; exit 1; }
echo "sonar watch on for ${WATCH}s at ${PI}. Ctrl+C turns it off. Wheels stay still."
end=$(( $(date +%s) + WATCH ))
next=$(( $(date +%s) + 30 ))
while [ "$(date +%s)" -lt "$end" ]; do
  now=$(date +%s)
  if [ "$now" -ge "$next" ]; then
    left=$(( end - now )); [ "$left" -lt 1 ] && left=1
    curl -sf -m 3 -X POST "$BASE/sonar_watch" -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" -d "{\"seconds\":$left}" >/dev/null || true
    next=$(( now + 30 ))
  fi
  python3 - "$BASE" << 'PY'
import json, sys, urllib.request
from datetime import datetime
url = sys.argv[1] + "/state"
try:
    with urllib.request.urlopen(url, timeout=2) as r:
        s = json.load(r)
except Exception:
    print(datetime.now().strftime("%H:%M:%S") + "  NO READING  (Pi did not answer)")
    raise SystemExit
cm, age = s.get("sonar_cm"), s.get("sonar_age_ms")
fresh = cm is not None and age is not None and age <= 800
if not fresh:
    label, bar, cm_t, age_t = "NO READING", "." * 40, "   --", "    --" if age is None else "%5d ms" % age
else:
    label = "BACKUP" if cm < 20 else "CLOSE" if cm < 45 else ""
    marks = round(min(200, max(0, cm)) / 200 * 40)
    bar = ("#" * marks).ljust(40, ".")
    cm_t, age_t = "%4d cm" % int(cm), "%5d ms" % int(age)
wheels = s.get("drive_sent") or [0, 0]
extra = "" if wheels == [0, 0] else "  WHEELS %s %s" % (wheels[0], wheels[1])
print("%s  %s  age %s  %s  %s%s" % (datetime.now().strftime("%H:%M:%S"), cm_t, age_t, bar, label, extra))
PY
  sleep 0.2
done
