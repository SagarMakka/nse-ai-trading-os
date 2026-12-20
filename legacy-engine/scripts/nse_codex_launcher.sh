#!/usr/bin/env bash
set -euo pipefail

APP_DIR="/root/nse-trading-engine"

if [[ ! -d "$APP_DIR" ]]; then
  echo "NSE_CODEX_BLOCKED: missing project root $APP_DIR" >&2
  exit 1
fi

cd "$APP_DIR"
echo "Starting Codex in forced NSE project root: $APP_DIR"
exec codex --cd "$APP_DIR" "$@"
