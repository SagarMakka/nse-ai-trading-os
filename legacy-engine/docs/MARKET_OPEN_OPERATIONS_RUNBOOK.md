# Market Open Operations Runbook

Use `nse-codex` only. Do not run raw Codex from an unknown working directory.

Never enable live trading. Keep PAPER mode and keep:
- `LIVE_NOT_ALLOWED=true`
- `live_order_enabled=false`
- `allow_live_trading=false`

Do not print `.env`, Dhan tokens, client IDs, access tokens, auth headers, or credentials.

## Pre-Market

Refresh the Dhan token using the existing token refresh flow before market open. Confirm credentials are present without printing them.

Create a checkpoint:

```bash
env PYTHONPATH=. venv/bin/python scripts/checkpoint_backup.py --label pre-market
```

Run offline acceptance:

```bash
env PYTHONPATH=. venv/bin/python scripts/paper_acceptance_check.py --offline-fixtures
```

Start the runtime in PAPER mode. This is the normal one-command path; if the market
is not open it arms the durable `nse-market-open-supervisor` tmux session and waits.
At market open the supervisor warms provider data, resumes full-universe discovery,
locks final30, and starts `nse-paper-session` only after PAPER safety gates pass.

```bash
nse-start
```

After the approved startup command returns, run one consolidated read-only market-open validation:

```bash
nse-market-open-validation --paper --audit-only
```

The report is PASS/FAIL and includes provider fresh LTP count, final30 lock, runtime scan count, fast monitor heartbeat age, EOD squareoff, stale open positions, date-scoped SL breach status, open positions, live flags, agent/war-room health, and the exact blocker for new entries.

When provider/Final30 hydration is intentionally required, use the explicit controlled mutation boundary:

```bash
nse-market-open-validation --paper --hydrate-and-validate
```

Neither validation mode starts a PAPER runtime or enables auto-approval.

Check Dhan budget/cooldown without calling Dhan:

```bash
env PYTHONPATH=. venv/bin/python scripts/dhan_budget_status.py
```

## Market-Open Canary

Run one small guarded canary:

```bash
env PYTHONPATH=. venv/bin/python scripts/market_open_canary.py --paper --max-symbols 10
```

If the market is closed, holiday, weekend, or cooldown is active, the canary must not call Dhan.

## Monday Validation

```bash
env PYTHONPATH=. venv/bin/python scripts/monday_market_validation.py --paper --no-auto-approval
```

This command keeps paper auto-approval stopped and prints the next safe action.

## Paper Session

The supervisor starts this automatically when final30 is locked. Manual start is only
for recovery after validation says it is safe:

```bash
nse-paper-start
```

Canonical tmux session: `nse-paper-session`. Legacy `tradingengine` sessions are
reported as conflicts and must be stopped before starting a new paper session.

## Paper Auto-Approval Rule

Do not start non-dry paper auto-approval until a dry-run passes:

```bash
curl -s -X POST http://127.0.0.1:8080/paperclip/war-room/paper-auto-approval/start \
  -H 'Content-Type: application/json' \
  -d '{"dry_run": true}'
```

Never start paper auto-approval if there is no candidate, market is closed, data is stale, Dhan cooldown is active, or risk/compliance/capital/agent gates are not passing.

If `PAPER_AUTO_APPROVAL=false`, the expected status is `MANUAL_DRY_RUN_REQUIRED`.
If `PAPER_AUTO_APPROVAL=true`, `nse-start` may enable date-scoped PAPER-only
auto-approval after final30, provider, monitor, risk, and EOD gates pass. Live flags
must remain false.

## Stale Market Cache Quarantine

If validation reports `PROVIDER_STALE_CACHE_ONLY` or stale cache is clearly masking
current-day readiness, quarantine market cache only:

```bash
nse-clear-stale-market-cache --paper --date YYYY-MM-DD
```

This archives and clears Dhan LTP/candle/snapshot/provider cache state only. It does
not touch orders, positions, trade journal, learning records, or audit history.

## Status Summary

```bash
env PYTHONPATH=. venv/bin/python scripts/status_summary.py
```

## EOD Paper Reconciliation

```bash
env PYTHONPATH=. venv/bin/python scripts/eod_paper_reconcile.py
```

Open paper positions require manual review. This script does not auto-close.

## Rollback

Dry-run first:

```bash
env PYTHONPATH=. venv/bin/python scripts/rollback_restore.py --backup /path/to/backup.tar.gz --dry-run
```

Actual restore requires explicit confirmation:

```bash
env PYTHONPATH=. venv/bin/python scripts/rollback_restore.py --backup /path/to/backup.tar.gz --confirm
```

After restore, PAPER mode is written back to `data/mode_state.json`.

## Verdicts

- `WAIT_FOR_MARKET_OPEN`: market is closed, weekend, holiday, pre-market, or post-market.
- `PROVIDER_COOLDOWN_ACTIVE`: Dhan cooldown is active. Do not retry.
- `PROVIDER_STALE_CACHE_ONLY`: cache is diagnostic only and cannot lock final30.
- `PROVIDER_AUTH_FAILED`: token/auth/IP gate failed; fix credentials/IP before retry.
- `PAPER_READY_WAITING_FOR_VALID_SIGNAL`: technical gates are ready but no valid setup exists.
- `PAPER_ORDER_READY`: candidate and gates are ready. Run paper auto-approval dry-run first.
- `PAPER_ORDER_PLACED`: paper order was placed, not live.
- `NO_VALID_SETUP_BUT_SYSTEM_READY`: strategy found no valid setup.
- `BLOCKED_WITH_CLEAR_REASON`: inspect blockers before proceeding.
