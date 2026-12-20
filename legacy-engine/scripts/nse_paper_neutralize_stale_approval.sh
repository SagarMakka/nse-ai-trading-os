#!/usr/bin/env bash
set -euo pipefail
cd /root/nse-trading-engine
if [ -f .env ]; then
  set -a
  . ./.env
  set +a
fi
exec env PYTHONPATH=. venv/bin/python scripts/neutralize_stale_auto_approval.py "$@"
