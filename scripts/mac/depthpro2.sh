#!/bin/bash
# Start, stop or check the read-only Depth Pro 2-S shadow on the Mac.
# Not auto-started. Does not talk to explorer, steering, safety or HA.
set -euo pipefail
VENV="${DEPTHPRO2_VENV:-$HOME/depthpro2-venv}"
REPO="${DEPTHPRO2_REPO:-$HOME/src/meccanoid-brain}"
PIDF="${DEPTHPRO2_PID:-$HOME/depthpro2-shadow.pid}"
LOG="${DEPTHPRO2_LOG:-$HOME/depthpro2-shadow.log}"
PY="$VENV/bin/python"
SCRIPT="$REPO/mac/depthpro2_shadow.py"
PORT="${DEPTHPRO2_PORT:-8791}"
CMD="${1:-}"
shift || true

is_running() {
  if [[ -f "$PIDF" ]]; then
    local pid; pid=$(cat "$PIDF")
    if kill -0 "$pid" 2>/dev/null; then
      echo "$pid"
      return 0
    fi
    rm -f "$PIDF"
  fi
  return 1
}

case "$CMD" in
  start)
    if pid=$(is_running); then
      echo "already running pid $pid"
      exit 0
    fi
    if [[ ! -x "$PY" ]]; then
      echo "missing venv at $VENV — create it first" >&2
      exit 1
    fi
    nohup "$PY" "$SCRIPT" "$@" >>"$LOG" 2>&1 &
    echo $! >"$PIDF"
    echo "started pid $(cat "$PIDF")  http://127.0.0.1:${PORT}/status"
    ;;
  stop)
    if pid=$(is_running); then
      kill "$pid" 2>/dev/null || true
      sleep 0.5
      kill -9 "$pid" 2>/dev/null || true
      rm -f "$PIDF"
      echo "stopped $pid"
    else
      echo "not running"
    fi
    ;;
  status)
    if pid=$(is_running); then
      echo "running pid $pid"
      curl -sS --max-time 2 "http://127.0.0.1:${PORT}/status" || true
      echo
    else
      echo "not running"
      exit 1
    fi
    ;;
  *)
    echo "usage: $0 start|stop|status  (optional extra args after start go to the script, e.g. --cam floor)"
    exit 1
    ;;
esac
