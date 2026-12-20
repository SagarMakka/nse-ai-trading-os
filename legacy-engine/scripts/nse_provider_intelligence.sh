#!/usr/bin/env sh
set -eu
cd "$(dirname "$0")/.."
exec env PYTHONPATH=. venv/bin/python scripts/provider_intelligence_report.py "$@"
