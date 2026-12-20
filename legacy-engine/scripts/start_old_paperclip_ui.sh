#!/usr/bin/env bash
set -euo pipefail

ROOT=/root/nse-trading-engine
OLD_HOME=/home/paperclip/.paperclip
WRONG_HOME=/tmp/paperclip-dashboard-ui
PAPERCLIP_USER=paperclip
PORT=13100
DB_PORT=54329
BASE_URL="http://127.0.0.1:${PORT}"
SERVER_BIN=/opt/paperclipai/node_modules/@paperclipai/server/dist/index.js
STATUS_SCRIPT="${ROOT}/scripts/paperclip_old_status.sh"
SYSTEMD_UNIT=paperclip-old-ui

fail() {
  echo "BLOCKED_WITH_CLEAR_REASON: $*" >&2
  exit 2
}

[[ ${EUID} -eq 0 ]] || fail "run this command as root"
[[ -d "$OLD_HOME" ]] || fail "verified old home is missing: ${OLD_HOME}"
[[ -f "${OLD_HOME}/instances/default/db/PG_VERSION" ]] || fail "verified old PostgreSQL cluster is missing"
[[ -f "$SERVER_BIN" ]] || fail "Paperclip server binary is missing: ${SERVER_BIN}"
[[ $(stat -c '%U:%G' "$OLD_HOME") == "${PAPERCLIP_USER}:${PAPERCLIP_USER}" ]] || fail "old home owner is not paperclip:paperclip"

process_home() {
  local pid=$1
  awk -v RS='\0' -F= '$1 == "PAPERCLIP_HOME" {sub(/^[^=]*=/, ""); print; exit}' "/proc/${pid}/environ" 2>/dev/null
}

route_code() {
  curl -sS --max-time 5 -o /dev/null -w '%{http_code}' "$1" 2>/dev/null || printf '000'
}

mapfile -t paperclip_pids < <(pgrep -f '^node .*/@paperclipai/server/dist/index\.js$' 2>/dev/null || true)
for pid in "${paperclip_pids[@]}"; do
  home=$(process_home "$pid")
  if [[ "$home" == "$WRONG_HOME" ]]; then
    echo "stopping_wrong_temp_process=pid:${pid}"
    kill -TERM "$pid"
  fi
done

for _ in {1..20}; do
  wrong_running=false
  mapfile -t paperclip_pids < <(pgrep -f '^node .*/@paperclipai/server/dist/index\.js$' 2>/dev/null || true)
  for pid in "${paperclip_pids[@]}"; do
    [[ $(process_home "$pid") == "$WRONG_HOME" ]] && wrong_running=true
  done
  [[ "$wrong_running" == false ]] && break
  sleep 1
done
[[ "$wrong_running" == false ]] || fail "wrong temporary Paperclip process did not stop"

if [[ -e "$WRONG_HOME" ]]; then
  quarantine="/var/tmp/quarantine-paperclip-dashboard-ui-$(date -u +%Y%m%d-%H%M%S)"
  [[ ! -e "$quarantine" ]] || fail "quarantine destination already exists: ${quarantine}"
  mv "$WRONG_HOME" "$quarantine"
  echo "quarantine_path=${quarantine}"
else
  echo "quarantine_path=ALREADY_ABSENT"
fi

correct_running=false
mapfile -t paperclip_pids < <(pgrep -f '^node .*/@paperclipai/server/dist/index\.js$' 2>/dev/null || true)
for pid in "${paperclip_pids[@]}"; do
  home=$(process_home "$pid")
  if [[ "$home" == "$OLD_HOME" ]]; then
    correct_running=true
    echo "old_paperclip_process=pid:${pid}"
  elif [[ -n "$home" ]]; then
    fail "another Paperclip process is running from unapproved home: ${home}"
  fi
done

if [[ "$correct_running" == false ]]; then
  if pgrep -af "postgres .* -D ${OLD_HOME}/instances/default/db" >/dev/null 2>&1; then
    fail "old PostgreSQL cluster is already active without its Paperclip server"
  fi
  if ss -ltnH | awk -v port=":${PORT}" '$4 ~ port "$" {found=1} END {exit !found}'; then
    fail "port ${PORT} is already in use by a non-Paperclip process"
  fi
  if ss -ltnH | awk -v port=":${DB_PORT}" '$4 ~ port "$" {found=1} END {exit !found}'; then
    fail "embedded PostgreSQL port ${DB_PORT} is already in use"
  fi

  stamp=$(date -u +%Y%m%dT%H%M%SZ)
  backup="/var/tmp/paperclip-old-home-prestart-${stamp}.tar.gz"
  umask 077
  tar -czf "$backup" -C /home/paperclip .paperclip
  gzip -t "$backup"
  echo "backup_path=${backup}"
  echo "backup_integrity=OK"

  systemd-run --quiet --collect --unit="$SYSTEMD_UNIT" \
    --uid="$PAPERCLIP_USER" --gid="$PAPERCLIP_USER" \
    --working-directory=/home/paperclip \
    --setenv="PAPERCLIP_HOME=${OLD_HOME}" \
    --setenv=HOST=127.0.0.1 \
    --setenv="PORT=${PORT}" \
    --setenv=HEARTBEAT_SCHEDULER_ENABLED=false \
    --setenv=PAPERCLIP_MIGRATION_PROMPT=never \
    --setenv=PAPERCLIP_MIGRATION_AUTO_APPLY=false \
    --setenv=PAPERCLIP_DB_BACKUP_ENABLED=false \
    "$SERVER_BIN"

  for _ in {1..30}; do
    [[ $(route_code "${BASE_URL}/NSE/issues") == 200 ]] && break
    sleep 1
  done
else
  echo "start_action=ALREADY_RUNNING_NO_DUPLICATE"
fi

root_code=$(route_code "${BASE_URL}/")
issues_code=$(route_code "${BASE_URL}/NSE/issues")
issue_code=$(route_code "${BASE_URL}/NSE/issues/NSE-53")
[[ "$root_code" == 200 ]] || fail "root route returned HTTP ${root_code}"
[[ "$issues_code" == 200 ]] || fail "NSE issue board returned HTTP ${issues_code}"
[[ "$issue_code" == 200 ]] || fail "NSE-53 returned HTTP ${issue_code}"

"$STATUS_SCRIPT"
echo "http://127.0.0.1:${PORT}/NSE/issues"
echo "http://127.0.0.1:${PORT}/NSE/issues/NSE-53"
echo "OLD_PAPERCLIP_UI_OK"
