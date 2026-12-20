# NSE PAPER Daily Operator Runbook

PAPER ONLY. Real broker execution remains permanently disabled. Never paste provider credentials into logs, chat, command arguments, or reports.

## One-time command installation

After the architecture release has passed its deferred full validation, install the reviewed wrappers:

```bash
cd /root/nse-trading-engine
sudo bash scripts/install_cli_wrappers.sh
```

Installation does not arm or start a runtime.

## Daily workflow

1. Complete Dhan authentication privately with the existing hidden-input workflow:

   ```bash
   cd /root/nse-trading-engine
   venv/bin/python -m app.dhan_credentials_cli
   ```

   This command is operator-only because it updates private credential storage. Do not run it through Codex and do not paste its inputs elsewhere.

2. Complete Zerodha authentication through the documented desktop workflow or hidden-stdin server completion in `docs/ZERODHA_ONE_CLICK_DAILY_AUTH.md`.

3. Record and verify only the non-secret preparation metadata:

   ```bash
   nse-paper-daily-auth-prepare --dhan-status READY --zerodha-status READY --secrets-shared NO
   nse-paper-daily-auth-status
   ```

   This record contains status declarations, the date, controller identity, and
   source digest only. It never contains provider credentials and does not
   substitute for market-time provider readiness.

4. Prepare the data-only lifecycle before requesting PAPER execution. Do not
   combine the completiond workflow below with the legacy `daily_start.py` /
   resident `market_open_supervisor.py` workflow: that supervisor can start its
   own PAPER child at market open and completiond classifies it as a conflict.
   On the current valid trading date, after private authentication, use the
   existing canonical plane authorities:

   ```bash
   venv/bin/python scripts/nse_market_data_plane.py premarket --date YYYY-MM-DD
   venv/bin/python scripts/nse_market_data_plane.py start --paper
   venv/bin/python scripts/nse_market_data_plane.py health --json
   ```

   These are provider/data operations, not permission to start a PAPER session.
   The start authority uses a generation-bound reservation to prevent duplicate
   workers. A stored token, a STARTING PID, or yesterday's registry is not proof
   of provider adoption. Require current-date identity, live subscriptions,
   current worker generation, healthy writer/queue and fresh exchange events.
   Refresh instrument masters through their supported provider commands when
   stale; do not edit their JSON manually.

   After market open, invoke the existing bounded Final30 producer, without
   starting the legacy supervisor:

   ```bash
   ./nse-market-open-validation --paper --hydrate-and-validate --json
   ```

   This producer may remain blocked pending genuine market data. Do not invent
   candles or Final30. Require the current-date 30-symbol lock and the configured
   minimum number of symbols with five completed current-session strategy bars
   (normally five-minute bars). `FINAL30_TRADE_DATA_READY` alone is insufficient.

   Then produce fresh execution-integrity evidence and aggregate domain evidence:

   ```bash
   nse-paper-reconcile
   nse-paper-daily-readiness
   ```

   Reconciliation is a bounded preparation action that writes a date- and
   source-digest-bound report. `nse-paper-daily-readiness` is an evidence
   aggregator: it reads the resident market-data plane, the existing
   current-date Final30/trade-data view, auth/source metadata, and the fresh
   reconciliation report. It does not call providers, hydrate, discover,
   start the plane, or run reconciliation. Missing, stale, mismatched, or
   blocked evidence remains BLOCKED. Supervised start rechecks the report
   binding and current plane ownership before delegating start.

   Reconciliation and readiness expire after ten minutes and are invalidated
   by source or execution identity changes. Re-run them immediately before
   admission if necessary. Do not start a PAPER session after market close.

5. Only while genuinely present and monitoring, start the date-bound supervised PAPER workflow:

   ```bash
   nse-paper-daily-start --confirm-present-and-monitoring --confirm-emergency-stop-ready
   ```

   The command refuses stale readiness, a future/wrong date, an expired cutoff, an invalid source freeze, missing supervision, provider NO_DATA, Final30 failure, canonical reconciliation failure, or a duplicate runtime. It delegates lifecycle and permit consumption to canonical authorities.

6. Observe and stop/report with:

   ```bash
   nse-paper-status
   nse-paper-daily-report
   nse-paper-emergency-stop
   nse-paper-reconcile
   ```

No manual JSON editing, dated launcher reuse, direct tmux management, or live-trading option is part of this workflow.

## Pilot workflow

The limited unattended pilot remains unavailable until the evidence-derived readiness certificate says `READY_FOR_LIMITED_UNATTENDED_PAPER_PILOT`. Pilot preparation also requires same-day green live-readiness evidence, an explicit pilot decision, a date-specific permit, emergency-contact acknowledgement, the frozen digest, and the safe-start cutoff.
