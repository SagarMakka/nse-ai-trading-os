# Status Taxonomy

Use these statuses for operator decisions. A clean no-trade day is valid.

Safe statuses:
- `MARKET_CLOSED_SAFE`: market is closed; no Dhan call should be made. Next: `env PYTHONPATH=. venv/bin/python scripts/status_summary.py`
- `HOLIDAY_SAFE`: exchange holiday; no Dhan call should be made. Next: `env PYTHONPATH=. venv/bin/python scripts/status_summary.py`
- `NO_VALID_SETUP_BUT_SYSTEM_READY`: market/data/safety gates are ready, but strategy found no setup. Next: `env PYTHONPATH=. venv/bin/python scripts/monday_market_validation.py --paper --no-auto-approval`
- `PAPER_READY_WAITING_FOR_SIGNAL`: system is ready and waiting. Next: `env PYTHONPATH=. venv/bin/python scripts/monday_market_validation.py --paper --no-auto-approval`
- `PAPER_ORDER_READY`: candidate exists; dry-run paper auto-approval only, then explicit operator approval.
- `PAPER_SESSION_RUNNING`: paper position/session is active; monitor paper state only.

Recoverable data/provider statuses:
- `DATA_NOT_READY_LTP`: run `env PYTHONPATH=. venv/bin/python scripts/market_open_canary.py --paper --max-symbols 10`
- `DATA_NOT_READY_CANDLES`: run `env PYTHONPATH=. venv/bin/python scripts/morning_startup.py --paper --core-only`
- `DATA_NOT_READY_UNIVERSE`: run `env PYTHONPATH=. venv/bin/python scripts/morning_startup.py --paper`
- `PROVIDER_TIMEOUT` or `PROVIDER_ERROR`: run `env PYTHONPATH=. venv/bin/python scripts/dhan_budget_status.py`
- `DHAN_COOLDOWN_ACTIVE`: wait; run `env PYTHONPATH=. venv/bin/python scripts/dhan_budget_status.py`

Safety blockers:
- `SAFETY_BLOCKER_LIVE_FLAGS`: stop. Run `env PYTHONPATH=. venv/bin/python scripts/operator_doctor.py --paper`
- `SAFETY_BLOCKER_WRONG_MODE`: force paper mode with `env PYTHONPATH=. venv/bin/python -m app.mode_manager paper`
- `PROJECT_ROOT_MISMATCH`: stop and use `/root/nse-trading-engine`

Runtime blockers:
- `READINESS_ENDPOINT_TIMEOUT`: run `env PYTHONPATH=. venv/bin/python scripts/operator_doctor.py --paper`
- `API_SERVER_DOWN`: run `./enginectl.sh restart`
- `CACHE_CORRUPT`: run `env PYTHONPATH=. venv/bin/python scripts/operator_doctor.py --paper`

Paper auto-approval being `STOPPED` is the safe default, not a blocker.

## NSE-69 Continuous PAPER Session

Session statuses:
- `PAPER_SESSION_READY`: loop initialized and ready to scan.
- `PAPER_SESSION_RUNNING`: loop is active.
- `PAPER_SESSION_NO_VALID_SETUP`: a cycle found no valid setup; continue scanning.
- `PAPER_SESSION_ORDER_PLACED`: explicit same-process PAPER approval placed a paper order.
- `PAPER_SESSION_MONITORING_POSITION`: loop is monitoring an open paper position.
- `PAPER_SESSION_EOD_RECONCILED`: market closed and EOD paper reconcile completed.
- `PAPER_SESSION_STOPPED_MARKET_CLOSED`: scanning stopped because the exchange session is closed.
- `PAPER_SESSION_STOPPED_OPERATOR`: operator requested stop or bounded test cycles ended.
- `PAPER_SESSION_STOPPED_SAFETY_BLOCKER`: PAPER mode or live safety flags are unsafe.
- `PAPER_SESSION_STOPPED_PROVIDER_BLOCKER`: provider/cooldown hard block without usable cache.
- `PAPER_SESSION_STOPPED_RUNTIME_BLOCKER`: lock/runtime/config issue requires operator review.

`NO_VALID_SETUP_BUT_SYSTEM_READY` and `NO_TRADE` are not loop-stopping conditions. They mean the current cycle had no setup and the session should continue while the market is open.

Cycle order counters:
- `historical_orders_count`: PAPER order records currently stored in `data/orders.json`; this can be non-zero from earlier sessions.
- `current_session_orders_placed`: PAPER orders placed by the currently running session process.
- `current_cycle_order_placed`: whether the current heartbeat placed a PAPER order.
- `orders_placed`: compatibility alias for `current_session_orders_placed`.

No-trade diagnostics:
- `candidate_reached_proceed_stage=false` means strategy selection did not produce a tradable candidate; inspect `best_rejected_candidate_symbol`, `score_components`, and `rejection_summary`.
- `candidate_reached_proceed_stage=true` with `final_decision=NO_TRADE` means strategy selection passed but a downstream gate blocked execution; inspect `risk_gate_reason`, `confidence_score`, and `required_confidence_threshold`.
- These fields are diagnostic only. They must not be used to lower thresholds, bypass risk, or auto-approve execution.

Recoverable session inputs:
- `CORE_LTP_ONLY`, `CANDLES_PARTIAL_STRATEGY_READY`, `DATA_NOT_READY_CANDLES`, `PROVIDER_ERROR`, `DHAN_CANDLE_PROVIDER_ERROR`, `DHAN_COOLDOWN_ACTIVE`, stale cache, DNS errors, and `DHAN_TOKEN_UNAUTHORIZED` are retry states for the continuous PAPER session.
- They may block trade creation for that cycle, but they do not stop the session unless PAPER safety is violated or the market closes.
- `TECHNICAL_BLOCKER_RUNTIME` is reserved for real runtime/system defects. No-setup, no-candidate, stale cache, and provider/candle recovery states must not be treated as unrecoverable runtime blockers.
