#!/usr/bin/env bash
set -euo pipefail
cd /root/nse-trading-engine
startup_client_id="${DHAN_CLIENT_ID-}"
startup_access_token="${DHAN_ACCESS_TOKEN-}"
if [ -f .env ]; then
  set -a
  . ./.env
  set +a
fi
if [ -n "$startup_client_id" ]; then
  export DHAN_CLIENT_ID="$startup_client_id"
fi
if [ -n "$startup_access_token" ]; then
  export DHAN_ACCESS_TOKEN="$startup_access_token"
fi
unset startup_client_id startup_access_token
exec env PYTHONPATH=. venv/bin/python scripts/paper_session_loop.py --paper "$@"
