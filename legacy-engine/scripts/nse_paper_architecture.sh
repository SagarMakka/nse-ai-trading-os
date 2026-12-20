#!/usr/bin/env bash
set -Eeuo pipefail

REPOSITORY='/root/nse-trading-engine'
PYTHON="$REPOSITORY/venv/bin/python"
CLI="$REPOSITORY/scripts/paper_architecture_cli.py"
NAME="$(/usr/bin/basename "$0")"

cd "$REPOSITORY"
umask 077

case "$NAME" in
  nse-paper-supervised-prepare) COMMAND='supervised-prepare'; set -- "$@" --execute ;;
  nse-paper-supervised-start) COMMAND='supervised-start'; set -- "$@" --execute ;;
  nse-paper-supervised-status) COMMAND='supervised-status' ;;
  nse-paper-supervised-stop) COMMAND='supervised-stop'; set -- "$@" --execute ;;
  nse-paper-supervised-report) COMMAND='supervised-report' ;;
  nse-paper-recovery-drill) COMMAND='recovery-drill'; set -- "$@" --execute ;;
  nse-paper-recovery-status) COMMAND='recovery-status' ;;
  nse-paper-recovery-report) COMMAND='recovery-report' ;;
  nse-paper-readiness-audit) COMMAND='readiness-audit' ;;
  nse-paper-readiness-report) COMMAND='readiness-report' ;;
  nse-paper-pilot-prepare) COMMAND='pilot-prepare'; set -- "$@" --execute ;;
  nse-paper-pilot-start) COMMAND='pilot-start'; set -- "$@" --execute ;;
  nse-paper-pilot-status) COMMAND='pilot-status' ;;
  nse-paper-pilot-stop) COMMAND='pilot-stop'; set -- "$@" --execute ;;
  nse-paper-pilot-report) COMMAND='pilot-report' ;;
  nse-paper-final-certify) COMMAND='final-certify'; set -- "$@" --execute ;;
  nse-paper-final-status) COMMAND='final-status' ;;
  nse-paper-final-backup) COMMAND='final-backup'; set -- "$@" --execute ;;
  nse-paper-daily-auth-prepare) COMMAND='daily-auth-prepare'; set -- "$@" --execute ;;
  nse-paper-daily-auth-status) COMMAND='daily-auth-status' ;;
  nse-paper-daily-readiness) COMMAND='daily-readiness'; set -- "$@" --execute ;;
  nse-paper-daily-start) COMMAND='daily-start'; set -- "$@" --execute ;;
  nse-paper-status) COMMAND='controller-status' ;;
  nse-paper-emergency-stop) COMMAND='supervised-stop'; set -- "$@" --execute ;;
  nse-paper-daily-report) COMMAND='daily-report' ;;
  nse-paper-reconcile) COMMAND='reconcile'; set -- "$@" --execute ;;
  nse-paper-controller-status) COMMAND='completion-status' ;;
  *)
    /usr/bin/printf 'unsupported command name: %s\n' "$NAME" >&2
    exit 2
    ;;
esac

exec "$PYTHON" "$CLI" "$COMMAND" "$@"
