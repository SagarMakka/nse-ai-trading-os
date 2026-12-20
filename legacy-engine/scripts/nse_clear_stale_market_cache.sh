#!/usr/bin/env bash
set -euo pipefail
cd /root/nse-trading-engine
exec env PYTHONPATH=. venv/bin/python scripts/clear_stale_market_cache.py "$@"
