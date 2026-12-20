#!/usr/bin/env bash
set -u

OLD_HOME=/home/paperclip/.paperclip
WRONG_HOME=/tmp/paperclip-dashboard-ui
PORT=13100
BASE_URL="http://127.0.0.1:${PORT}"

process_home() {
  local pid=$1
  awk -v RS='\0' -F= '$1 == "PAPERCLIP_HOME" {sub(/^[^=]*=/, ""); print; exit}' "/proc/${pid}/environ" 2>/dev/null
}

process_port() {
  local pid=$1
  awk -v RS='\0' -F= '$1 == "PORT" {sub(/^[^=]*=/, ""); print; exit}' "/proc/${pid}/environ" 2>/dev/null
}

route_code() {
  curl -sS --max-time 5 -o /dev/null -w '%{http_code}' "$1" 2>/dev/null || printf '000'
}

mapfile -t pids < <(pgrep -f '^node .*/@paperclipai/server/dist/index\.js$' 2>/dev/null || true)

if ((${#pids[@]} == 0)); then
  echo "running_process=NONE"
  echo "current_paperclip_home=NONE"
  echo "current_port=NONE"
  echo "correct_old_home=false"
  echo "wrong_temp_home=false"
  echo "root_http=$(route_code "${BASE_URL}/")"
  echo "issues_http=$(route_code "${BASE_URL}/NSE/issues")"
  echo "nse_53_http=$(route_code "${BASE_URL}/NSE/issues/NSE-53")"
  echo "PAPERCLIP_NOT_RUNNING"
  exit 1
fi

correct=false
wrong=false
unknown=false
for pid in "${pids[@]}"; do
  home=$(process_home "$pid")
  port=$(process_port "$pid")
  [[ -n "$home" ]] || home=UNKNOWN
  [[ -n "$port" ]] || port=UNKNOWN
  echo "running_process=pid:${pid}"
  echo "current_paperclip_home=${home}"
  echo "current_port=${port}"
  [[ "$home" == "$OLD_HOME" && "$port" == "$PORT" ]] && correct=true
  [[ "$home" == "$WRONG_HOME" ]] && wrong=true
  [[ "$home" == UNKNOWN ]] && unknown=true
done

root_code=$(route_code "${BASE_URL}/")
issues_code=$(route_code "${BASE_URL}/NSE/issues")
issue_code=$(route_code "${BASE_URL}/NSE/issues/NSE-53")
echo "correct_old_home=${correct}"
echo "wrong_temp_home=${wrong}"
echo "root_http=${root_code}"
echo "issues_http=${issues_code}"
echo "nse_53_http=${issue_code}"

if [[ "$wrong" == true ]]; then
  echo "WRONG_TEMP_ONBOARDING_HOME"
  exit 1
fi
if [[ "$correct" == true && "$root_code" == 200 && "$issues_code" == 200 && "$issue_code" == 200 ]]; then
  echo "OLD_PAPERCLIP_UI_OK"
  exit 0
fi
if [[ "$unknown" == true ]]; then
  echo "BLOCKED_WITH_CLEAR_REASON: cannot determine PAPERCLIP_HOME for a running Paperclip process"
else
  echo "BLOCKED_WITH_CLEAR_REASON: Paperclip process or NSE issue-board routes do not match the verified old home"
fi
exit 2
