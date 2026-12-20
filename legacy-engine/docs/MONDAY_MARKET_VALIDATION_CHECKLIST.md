# Monday Market Validation Checklist

Use this checklist on the next trading day.

Safety rules:
- Never run raw Codex; use `nse-codex`.
- Never enable live trading.
- Keep `LIVE_NOT_ALLOWED=true`, `live_order_enabled=false`, and `allow_live_trading=false`.
- Do not start paper auto-approval until dry-run says `PAPER_AUTO_APPROVAL_DRY_RUN_PASS`.
- Do not run Dhan checks when the market is closed, it is a weekend, it is an exchange holiday, or provider cooldown is active.

Before market open:

```bash
env PYTHONPATH=. venv/bin/python scripts/paper_acceptance_check.py --offline-fixtures
```

Refresh the Dhan token before market open using the existing credential flow. Do not print tokens or `.env`.

Morning startup:

```bash
env PYTHONPATH=. venv/bin/python scripts/morning_startup.py --paper
```

Monday guarded validation:

```bash
env PYTHONPATH=. venv/bin/python scripts/monday_market_validation.py --paper --no-auto-approval
```

Status summary:

```bash
env PYTHONPATH=. venv/bin/python scripts/status_summary.py
```

Run a paper session only when:
- market status is `MARKET_OPEN`
- Dhan cooldown is clear
- LTP and candles are fresh
- paper readiness is `NO_VALID_SETUP_BUT_SYSTEM_READY`, `PAPER_READY_WAITING_FOR_SIGNAL`, or `PAPER_ORDER_READY`
- live flags remain blocked

Do not start paper auto-approval when:
- no current candidate exists
- market is closed
- provider cooldown is active
- candles or LTP are missing/stale
- risk, compliance, capital, duplicate-position, or agent approval gates are not passing

Dry-run paper auto-approval first:

```bash
curl -s -X POST http://127.0.0.1:8080/paperclip/war-room/paper-auto-approval/start \
  -H 'Content-Type: application/json' \
  -d '{"dry_run": true}'
```

Acceptance criteria for `PAPER_ORDER_READY`:
- candidate exists
- strategy score breakdown exists
- liquidity status is `LIQUIDITY_OK` or `LIQUIDITY_PARTIAL_OK`
- LTP and candles are fresh
- required agents have approved and no veto exists
- risk, compliance, and capital pass
- duplicate-position guard passes
- open positions are below the configured max
- daily trade count is below the configured max
- paper auto-approval dry-run passes
- live remains blocked

Valid no-trade result:
- `NO_VALID_SETUP_BUT_SYSTEM_READY` means data/safety gates are ready, but no real setup exists.
- Do not force trades.

If readiness times out:

```bash
env PYTHONPATH=. venv/bin/python scripts/operator_doctor.py --paper
```
