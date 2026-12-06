#!/bin/bash
# One command from the Mac. Pulls main and installs the changed Pi, Mac, and HA files.
#   ~/src/meccanoid-brain/scripts/mac/deploy.sh
#   ~/src/meccanoid-brain/scripts/mac/deploy.sh --dry-run
#   ~/src/meccanoid-brain/scripts/mac/deploy.sh rollback
set -euo pipefail
ROOT=$(CDPATH= cd -- "$(dirname "$0")/../.." && pwd)
export MECC_REPO="$ROOT"
export MECC_HOST=mac
exec python3 "$ROOT/scripts/deploy.py" "$@"
