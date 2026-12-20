#!/usr/bin/env bash
set -euo pipefail
cd /root/nse-trading-engine
if [ -f .env ]; then
  set -a
  . ./.env
  set +a
fi
exec env PYTHONPATH=. venv/bin/python scripts/paper_operator.py start "$@"
