#!/usr/bin/env bash
set -e

APP_DIR="/root/nse-trading-engine"
SESSION="tradingengine"
API_PORT="8080"
API_HOST="127.0.0.1"
APP_MODULE="app.api_server:app"
STARTUP_COMMAND="python3 -m uvicorn ${APP_MODULE} --host ${API_HOST} --port ${API_PORT}"

cd "$APP_DIR"
mkdir -p logs data

port_pid() {
  ss -ltnp 2>/dev/null | awk -v p=":${API_PORT}" '$4 ~ p {print $NF}' | sed -n 's/.*pid=\([0-9]\+\).*/\1/p' | head -n1
}

assert_port_authority() {
  local pid
  pid="$(port_pid)"
  if [[ -z "$pid" ]]; then
    return 0
  fi
  local owner cmd
  owner="$(ps -o user= -p "$pid" 2>/dev/null | tr -d ' ')"
  cmd="$(ps -o args= -p "$pid" 2>/dev/null)"
  if [[ "$owner" != "$(id -un)" ]]; then
    echo "AUTHORITY_CONFLICT: port ${API_PORT} held by pid=${pid} owner=${owner}"
    echo "AUTHORITY_CONFLICT_CMD: ${cmd}"
    return 1
  fi
  return 0
}

stop_local_processes() {
  tmux kill-session -t "$SESSION" 2>/dev/null || true
  pkill -f "uvicorn app.api_server:app" 2>/dev/null || true
  pkill -f "python3 -u -m app.main" 2>/dev/null || true
}

print_runtime_fingerprint() {
  local fp_file="data/runtime_fingerprint.json"
  local i
  for i in {1..10}; do
    if curl -fsS "http://${API_HOST}:${API_PORT}/paperclip/runtime/fingerprint" > "${fp_file}" 2>/dev/null; then
      break
    fi
    sleep 1
  done
  local route_count served_module cwd py
  route_count="$(jq -r '.route_count // "unknown"' "${fp_file}" 2>/dev/null || echo unknown)"
  served_module="$(jq -r '.served_module // "unknown"' "${fp_file}" 2>/dev/null || echo unknown)"
  cwd="$(jq -r '.cwd // "unknown"' "${fp_file}" 2>/dev/null || echo unknown)"
  py="$(jq -r '.python_executable // "unknown"' "${fp_file}" 2>/dev/null || echo unknown)"
  echo "runtime_fingerprint=$(cat "${fp_file}" 2>/dev/null || echo '{}')"
  echo "served_module=${served_module}"
  echo "cwd=${cwd}"
  echo "python_executable=${py}"
  echo "route_count=${route_count}"
  echo "paper_auto_approval_routes_present=$(jq -r '.paper_auto_approval_routes_present // false' "${fp_file}" 2>/dev/null || echo false)"
  echo "runtime_fingerprint_route_present=$(jq -r '.runtime_fingerprint_route_present // false' "${fp_file}" 2>/dev/null || echo false)"
}

case "$1" in
  start)
    stop_local_processes
    if ! assert_port_authority; then
      exit 1
    fi
    tmux new-session -d -s "$SESSION" "cd $APP_DIR && source venv/bin/activate && export NSE_ENGINE_STARTUP_COMMAND='${STARTUP_COMMAND}' && ${STARTUP_COMMAND} >> logs/api.log 2>&1"
    tmux display-message -p -t "$SESSION" "#{pane_pid}" > data/api.pid
    print_runtime_fingerprint
    echo "ENGINE_STARTED"
    ;;

  stop)
    stop_local_processes
    echo "ENGINE_STOPPED"
    ;;

  restart)
    stop_local_processes
    if ! assert_port_authority; then
      exit 1
    fi
    tmux new-session -d -s "$SESSION" "cd $APP_DIR && source venv/bin/activate && export NSE_ENGINE_STARTUP_COMMAND='${STARTUP_COMMAND}' && ${STARTUP_COMMAND} >> logs/api.log 2>&1"
    tmux display-message -p -t "$SESSION" "#{pane_pid}" > data/api.pid
    print_runtime_fingerprint
    echo "ENGINE_RESTARTED"
    ;;

  status)
    echo "=== TMUX ==="
    tmux ls 2>/dev/null || true
    echo ""
    echo "=== ENGINE PROCESS ==="
    ps -ef | grep "uvicorn app.api_server:app" | grep -v grep || true
    echo ""
    echo "=== MODE ==="
    source venv/bin/activate
    python3 -m app.mode_manager status
    echo ""
    echo "=== API HEALTH ==="
    curl -s http://${API_HOST}:${API_PORT}/health || true
    echo ""
    ;;

  logs)
    tail -n 80 logs/engine.log
    ;;

  follow)
    tail -f logs/engine.log
    ;;

  api-start)
    "$0" start
    ;;

  api-stop)
    pkill -f "uvicorn app.api_server:app" 2>/dev/null || true
    echo "API_STOPPED"
    ;;

  api-logs)
    tail -n 80 logs/api.log
    ;;

  paper)
    source venv/bin/activate
    python3 -m app.mode_manager paper
    ;;

  live)
    echo "LIVE_NOT_ALLOWED: enginectl is locked to PAPER mode for NSE-53"
    exit 1
    ;;

  halt)
    source venv/bin/activate
    python3 -m app.kill_cli halt --reason "${2:-Manual emergency halt}"
    ;;

  resume)
    source venv/bin/activate
    python3 -m app.kill_cli resume
    ;;

  kill-status)
    source venv/bin/activate
    python3 -m app.kill_cli status
    ;;

  readiness)
    curl -s http://${API_HOST}:${API_PORT}/readiness
    echo ""
    ;;

  dhan-credentials)
    source venv/bin/activate
    python3 -m app.dhan_credentials_cli
    ;;

  dhan-show)
    source venv/bin/activate
    python3 -m app.dhan_config_helper show
    ;;

  *)
    echo "Usage: ./enginectl.sh {start|stop|restart|status|logs|follow|api-start|api-stop|api-logs|paper|live|halt|resume|kill-status|readiness}"
    ;;
esac
