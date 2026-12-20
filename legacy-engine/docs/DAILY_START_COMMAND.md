# Daily Start Command

Use `nse-codex` for Codex work in this project. Do not use raw `codex`; the launcher pins the correct root at `/root/nse-trading-engine`.

## Dhan Token Refresh

Before market open, get a fresh Dhan access token from DhanHQ using the normal DhanHQ login/token flow. Keep the token private.

Run either command:

```bash
start
```

or:

```bash
nse-start
```

The startup command asks for the Dhan client ID and then reads the access token with hidden input. It backs up `.env` before updating only `DHAN_CLIENT_ID` and `DHAN_ACCESS_TOKEN`.

Skip token refresh only when the current token is already valid:

```bash
start --skip-token
```

Open Codex after safety checks pass:

```bash
start --open-codex
```

## Safety Rules

The command forces PAPER mode and keeps live trading blocked:

- `LIVE_NOT_ALLOWED=true`
- `live_order_enabled=false`
- `allow_live_trading=false`

Paper auto-approval remains stopped by default. If the system reaches `PAPER_ORDER_READY`, run the paper auto-approval dry-run first. Do not start non-dry auto approval unless all paper gates pass and the operator explicitly intends to do so.

## Stale Paper Positions

Closed paper orders are preserved as history.

Open PAPER positions from a previous day block startup with `STALE_PAPER_POSITION_REVIEW_REQUIRED`. Review them manually. To archive and close only stale PAPER positions, never real broker state, run:

```bash
start --skip-token --reset-stale-paper
```

## Expected Verdicts

- `MARKET_CLOSED_SAFE`: market is closed and no Dhan call should be made.
- `WAIT_FOR_MARKET_OPEN`: startup is safe; wait for market open.
- `CANARY_DATA_OK`: market-open canary found usable data.
- `PAPER_READY_WAITING_FOR_VALID_SIGNAL`: paper system is ready but no valid setup exists.
- `PAPER_ORDER_READY`: all gates passed; dry-run paper auto approval is required before any non-dry action.
- `BLOCKED_WITH_CLEAR_REASON`: startup stopped with a specific blocker.

## Related Commands

```bash
env PYTHONPATH=. venv/bin/python scripts/dhan_budget_status.py
env PYTHONPATH=. venv/bin/python scripts/market_open_canary.py --paper --max-symbols 10
env PYTHONPATH=. venv/bin/python scripts/monday_market_validation.py --paper --no-auto-approval
env PYTHONPATH=. venv/bin/python scripts/status_summary.py
```
