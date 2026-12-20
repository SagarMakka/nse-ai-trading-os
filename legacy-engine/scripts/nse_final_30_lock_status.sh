#!/usr/bin/env bash
set -euo pipefail
cd /root/nse-trading-engine
exec env PYTHONPATH=. venv/bin/python scripts/final_30_lock_status.py "$@"
