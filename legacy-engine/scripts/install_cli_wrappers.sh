#!/usr/bin/env bash
set -euo pipefail

ROOT=/root/nse-trading-engine
install -m 0755 "$ROOT/nse-provider-diagnose" /usr/local/bin/nse-provider-diagnose
install -m 0755 "$ROOT/scripts/nse_paper_tail.sh" /usr/local/bin/nse-paper-tail
install -m 0755 "$ROOT/scripts/nse_paper_tail.sh" /usr/local/bin/nse-paper-monitor
install -m 0755 "$ROOT/scripts/nse_zerodha_token_setup.sh" /usr/local/bin/nse-zerodha-token-setup
install -m 0755 "$ROOT/scripts/nse_zerodha_instruments_refresh.sh" /usr/local/bin/nse-zerodha-instruments-refresh
install -m 0755 "$ROOT/scripts/nse_zerodha_preflight.sh" /usr/local/bin/nse-zerodha-preflight
install -m 0755 "$ROOT/scripts/nse_zerodha_auth.sh" /usr/local/bin/nse-zerodha-auth
install -m 0755 "$ROOT/scripts/nse_paper_neutralize_stale_approval.sh" /usr/local/bin/nse-paper-neutralize-stale-approval
install -m 0755 "$ROOT/scripts/nse_live_console.sh" /usr/local/bin/nse-live-console
install -m 0755 "$ROOT/scripts/start-paperclip" /usr/local/bin/start-paperclip
install -m 0755 "$ROOT/scripts/paperclip-old-start" /usr/local/bin/paperclip-old-start
install -m 0755 "$ROOT/scripts/paperclip-old-status" /usr/local/bin/paperclip-old-status

# PAPER-only architecture facade. Every name delegates to one reviewed source
# of truth; installation does not arm a controller or start a provider/runtime.
ARCHITECTURE_WRAPPER="$ROOT/scripts/nse_paper_architecture.sh"
for command in \
    nse-paper-supervised-prepare \
    nse-paper-supervised-start \
    nse-paper-supervised-status \
    nse-paper-supervised-stop \
    nse-paper-supervised-report \
    nse-paper-recovery-drill \
    nse-paper-recovery-status \
    nse-paper-recovery-report \
    nse-paper-readiness-audit \
    nse-paper-readiness-report \
    nse-paper-pilot-prepare \
    nse-paper-pilot-start \
    nse-paper-pilot-status \
    nse-paper-pilot-stop \
    nse-paper-pilot-report \
    nse-paper-final-certify \
    nse-paper-final-status \
    nse-paper-final-backup \
    nse-paper-daily-auth-prepare \
    nse-paper-daily-auth-status \
    nse-paper-daily-readiness \
    nse-paper-daily-start \
    nse-paper-status \
    nse-paper-emergency-stop \
    nse-paper-daily-report \
    nse-paper-reconcile \
    nse-paper-controller-status
do
    install -m 0755 "$ARCHITECTURE_WRAPPER" "/usr/local/bin/$command"
done
