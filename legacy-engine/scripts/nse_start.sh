#!/usr/bin/env bash
set -euo pipefail

APP_DIR="/root/nse-trading-engine"
cd "$APP_DIR"
if [ -f .env ]; then
  set -a
  . ./.env
  set +a
fi
source venv/bin/activate
exec env PYTHONPATH=. venv/bin/python scripts/daily_start.py "$@"
