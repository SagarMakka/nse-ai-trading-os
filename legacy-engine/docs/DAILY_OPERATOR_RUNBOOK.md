# Daily Operator Runbook

Morning command:

```bash
nse-start
```

Rules:
- Work only from `/root/nse-trading-engine`.
- Use `nse-codex` to open Codex. Never use raw `codex`.
- Stop immediately if the root is `/opt/paperclipai`.
- Keep PAPER mode only.
- Do not enable live trading.
- Do not start paper auto-approval until dry-run passes and the operator explicitly approves.
- Do not run Dhan checks on weekend, exchange holiday, or outside market session.

Expected good outcomes:
- `NO_VALID_SETUP_BUT_SYSTEM_READY`: system is ready, but there is no real setup.
- `PAPER_READY_WAITING_FOR_SIGNAL`: system is ready and waiting.
- `PAPER_ORDER_READY`: a real paper candidate exists; run only the dry-run approval command shown by status.
- `MARKET_CLOSED_SAFE` or `HOLIDAY_SAFE`: no Dhan call needed.

Safe checks:

```bash
env PYTHONPATH=. venv/bin/python scripts/status_summary.py
env PYTHONPATH=. venv/bin/python scripts/operator_doctor.py --paper
```

If Dhan/provider problems appear:

```bash
env PYTHONPATH=. venv/bin/python scripts/dhan_budget_status.py
```

If data is not ready during market hours:

```bash
env PYTHONPATH=. venv/bin/python scripts/market_open_canary.py --paper --max-symbols 10
env PYTHONPATH=. venv/bin/python scripts/morning_startup.py --paper --core-only
```

Never force trades. A no-trade day is valid.

## Continuous PAPER Session

After `nse-start` and a clean PAPER readiness check, start continuous scanning:

```bash
nse-paper-start
```

`nse-paper-start` creates tmux session `nse-paper-session` and runs:

```bash
cd /root/nse-trading-engine && nse-paper-session --interval-seconds 60 >> logs/paper_session.log 2>&1
```

It refuses to start if the tmux session already exists or PAPER/live safety flags are unsafe.

Dry-run test:

```bash
dry_run_root="$(mktemp -d /tmp/nse-paper-session-dry-run.XXXXXX)"
env PYTHONPATH=. venv/bin/python scripts/paper_session_loop.py --paper --dry-run --state-root "$dry_run_root" --cycles 3
```

Stop request:

```bash
nse-paper-stop
```

`nse-paper-stop` sends `nse-paper-session --stop` first, waits for the loop to exit, and only then kills the tmux session if it is still present. Logs and state files are preserved.

Status view:

```bash
nse-paper-check
```

Full diagnostic view:

```bash
nse-paper-status
```

Log tail:

```bash
nse-paper-tail --human
nse-paper-tail --human --once
```

The human dashboard is the default and shows PAPER safety, readiness, entry
blockers, the current decision, positions, and up to three warnings. Use
`--verbose` for all warnings and Final30 symbols. The previous raw log stream is
available explicitly with `nse-paper-tail --raw`; `--raw --once` prints the most
recent non-empty log line. `nse-paper-monitor --once` is an alias for the human
view.

Operational notes:
- One active session is enforced by `data/paper_session.lock`.
- Session state is written to `data/paper_session_state.json`.
- Cycle heartbeats are appended to `data/paper_session_cycles.jsonl`.
- Universe scanner snapshots are written to `data/universe_scan_snapshot.json` and the current strategy candidate pool to `data/universe_scan_candidates.json`.
- The scanner is PAPER-only and cache-first. It widens discovery from the full NSE equity master, filters stale/illiquid/invalid symbols, ranks eligible symbols, and passes the top configured candidates into the strategy/agent pipeline. It does not place orders or change risk gates.
- Scanner defaults can be adjusted with:
  - `NSE_SCANNER_ENABLED=true`
  - `NSE_SCANNER_FINAL_COUNT=30`
  - `NSE_SCANNER_STAGE1_MAX_SYMBOLS=300`
  - `NSE_SCANNER_STAGE2_MAX_SYMBOLS=100`
  - `NSE_SCANNER_MIN_PRICE=50`
  - `NSE_SCANNER_MAX_PRICE=5000`
  - `NSE_SCANNER_MIN_TURNOVER=1000000`
  - `NSE_SCANNER_MAX_SPREAD_BPS=40`
  - `NSE_SCANNER_MIN_CANDLE_COUNT=3`
  - `NSE_SCANNER_MIN_ATR_PCT=0.25`
  - `NSE_SCANNER_ACTIVE_WINDOWS=09:20-11:30,13:30-14:45`
  - `NSE_SCANNER_SLOW_WINDOW=11:30-13:30`
  - `NSE_SCANNER_NO_NEW_ENTRY_AFTER=14:45`
- No-trade diagnostics in each heartbeat and `nse-paper-check` show:
  - `no_trade_reason`
  - `best_rejected_candidate_symbol`
  - `confidence_score`
  - `required_confidence_threshold`
  - `score_components`
  - `rejection_summary`
  - `risk_gate_reason`
  - `candidate_reached_proceed_stage`
- Scanner diagnostics in each heartbeat and `nse-paper-check` show:
  - `scanner_enabled`
  - `universe_count`
  - `scanned_count`
  - `eligible_count`
  - `selected_candidates_count`
  - `selected_candidates`
  - `top_rejection_reasons`
  - `latest_no_trade_reason`
- Order counters are intentionally split:
  - `historical_orders_count`: PAPER orders already present in `data/orders.json`, including old closed orders.
  - `current_session_orders_placed`: PAPER orders placed by the currently running `nse-paper-session` process.
  - `current_cycle_order_placed`: `true` only when this specific cycle placed a PAPER order.
  - `orders_placed`: compatibility alias for `current_session_orders_placed`; it is not the historical file count.
- `NO_VALID_SETUP_BUT_SYSTEM_READY`, `NO_TRADE`, and `NO_STRATEGY_SETUP` continue scanning.
- `CORE_LTP_ONLY`, partial/stale candles, Dhan cooldown, DNS/provider errors, and candle provider errors are recoverable; the loop logs them, sleeps, and retries without placing trades.
- Paper auto-approval remains `STOPPED` by default.
- If a valid candidate appears, the loop reports `PAPER_ORDER_READY` unless the operator explicitly approves continuous PAPER execution for that process by typing `YES`.
- The approval is PAPER-only, in-memory for that loop process, and resets after stop/restart/EOD.

Troubleshooting:
- If status shows `DHAN_TOKEN_UNAUTHORIZED`, update credentials with `nse-start`; the provider is cooled down to prevent request spam.
- If canary sees candles but readiness looks stale, run `nse-paper-status` and inspect `market_data_snapshot`, `provider_state`, and the latest cycle heartbeats.
- If a stale lock remains after a crash, the loop will remove it when the recorded PID is dead or the lock ages out.
