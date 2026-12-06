#!/bin/bash
# Dry checks only. No servo or motion commands are sent.
set -u
ROOT=$(CDPATH= cd -- "$(dirname "$0")/../.." && pwd)
f=0
python3 -m unittest discover -s "$ROOT/tests" -p 'test_deploy_plan.py' || f=1
python3 -m unittest discover -s "$ROOT/tests" -p 'test_map_card.py' || f=1
D=${MECC_DIR:-$HOME/meccanoid-brain-v2}
if [ -d "$D" ]; then
  cd "$D" || exit 1
  for x in *.py; do
    if [ -x .venv-depth/bin/python ]; then
      .venv-depth/bin/python -m py_compile "$x" 2>/dev/null || { echo "FAIL compile $x"; f=1; }
    fi
  done
  for x in *.plist; do plutil -lint -s "$x" || { echo "FAIL plist $x"; f=1; }; done
  for e in brain.env hb.env ha_pub.env; do
    [ -f "$e" ] && [ "$(stat -f %Lp "$e" 2>/dev/null || stat -c %a "$e")" = 600 ] || echo "WARN $e missing or not 600"
  done
  c=$(curl -s -o /dev/null -m 3 -w "%{http_code}" http://127.0.0.1:8790/floor_hint || true)
  echo "floor_hint http=$c"
fi
[ "$f" = 0 ] && echo "TEST PASS (dry)" || echo "TEST FAIL"
exit "$f"
