#!/bin/bash
# One-line status per service. Read-only. Pi units are user units.
PI=${PI_IP:-${PI_HOST:-meccy-pi.local}}
for s in brain-v2 sentry depth hb state-pub; do
  l=$(launchctl list | awk -v n="com.barnettlabs.meccanoid-$s" '$3==n{print "pid="$1" exit="$2}')
  echo "$s: ${l:-not loaded}"
done
p() { curl -s -o /dev/null -m 3 -w "%{http_code}" "$1" 2>/dev/null || true; }
echo "v1 :8765 health: $(p http://127.0.0.1:8765/health)"
echo "brain :8775 settings: $(p http://127.0.0.1:8775/settings)"
echo "depth :8790 floor_hint: $(p http://127.0.0.1:8790/floor_hint)"
echo "depth :8790 hint: $(p http://127.0.0.1:8790/hint)"
echo "pi snap :8770: $(p http://$PI:8770/snap.jpg)"
ssh -o BatchMode=yes -o ConnectTimeout=8 pi5 'export XDG_RUNTIME_DIR=/run/user/$(id -u); systemctl --user is-active motion-safety meccanoid-explorer meccanoid-cam' 2>/dev/null \
  | awk 'BEGIN{printf "pi units (systemctl --user is-active): "} {printf "%s ", $0} END{print ""}' \
  || echo "pi units: unreachable"
for v in 8765 8766; do nc -z -G 2 127.0.0.1 $v 2>/dev/null && echo "v1 :$v open" || echo "v1 :$v closed"; done
