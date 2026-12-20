#!/usr/bin/env bash
set -euo pipefail
cd /root/nse-trading-engine
exec env PYTHONPATH=. venv/bin/python scripts/strategy_lab_cli.py hypotheses "$@"
