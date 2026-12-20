# Paper / Live Readiness Runbook

This system operates in PAPER mode only. Live trading is permanently disabled and must not be enabled by preflight, diagnostics, Paperclip, agents, operators, or Codex.

## Morning Startup Checklist

1. Confirm working directory is `/root/nse-trading-engine`.
2. Run `venv/bin/python -m app.mode_manager paper`.
3. Restart with `./enginectl.sh restart`.
4. Verify `/paperclip/runtime/fingerprint` reports `app.api_server:app`.
5. Verify `/readiness` remains `PAPER_ONLY_SAFE`.
6. Verify `live_not_allowed=true`, `live_order_enabled=false`, and `allow_live_trading=false`.
7. Run `/paperclip/preflight`.
8. Start war room only if preflight is not blocked by calendar, provider, stale session, risk, compliance, scope, Paperclip runtime, or agent health.

## Holiday / Closed Market Behavior

The exchange calendar is checked before Dhan LTP. If the status is `EXCHANGE_HOLIDAY`, `WEEKEND_CLOSED`, `OUTSIDE_SESSION`, `PRE_MARKET`, `POST_MARKET`, or `UNKNOWN_CALENDAR`, the provider must not call Dhan LTP except through an explicit forced diagnostic. The expected preflight result on a holiday is `PAPER_MARKET_CLOSED_SAFE`.

## Dhan 429 / 805 Behavior

Dhan 429 or code 805 creates cooldown. There is no immediate retry. During cooldown, only a fresh non-empty cache within TTL may be used. Empty or stale cache blocks trading and auto-approval.

## Dhan Empty Data Behavior

HTTP 200 with empty data on a closed market is classified as market closed by the calendar guard. HTTP 200 with empty data during market-open simulation is `ENTITLEMENT_EMPTY` / `DHAN_RETURNED_EMPTY_DATA` and blocks auto-approval.

## Token / Auth Behavior

Diagnostics may print only boolean `token_present` and `client_id_present` metadata. They must never print tokens, client IDs, credential fragments, `.env`, or authorization headers.

## Paperclip Runner Failure Handling

`NO_LIVE_EXECUTION_PATH` is classified explicitly and has no trading safety impact by itself. A verified target-host Codex fix may be recorded as `CODEX_MANUAL_RESOLUTION`. Paperclip runner failures must not trigger live trading.

## Paperclip Reliability Checks

Run these before tomorrow's trading workflow:

`pwd`

Expected: `/root/nse-trading-engine`.

`curl -s http://127.0.0.1:8080/paperclip/runtime/health; echo`

Expected: `runtime_status=RUNTIME_OK`, served module `app.api_server:app`, and no missing required Paperclip routes.

`curl -s http://127.0.0.1:8080/paperclip/startup-self-test; echo`

Expected during a holiday or closed session: `STARTUP_MARKET_CLOSED_SAFE`. Expected during a valid open session with all dependencies loaded: `STARTUP_OK`.

`curl -s http://127.0.0.1:8080/paperclip/issue-runner/status; echo`

Expected after manual Codex target-host work: `CODEX_MANUAL_RESOLUTION`. If the status is `NO_LIVE_EXECUTION_PATH`, record or verify the manual resolution instead of retrying the same runner path. If the status is `RECOVERY_LOOP_DETECTED`, stop automatic wakes and triage manually.

`curl -s http://127.0.0.1:8080/paperclip/agents/health; echo`

On market-closed days, agents should show `MARKET_CLOSED_BLOCKED`, not unhandled `ERROR`.

## Recovery Card / Agent Loop Handling

Repeated identical Paperclip failures are classified as `RECOVERY_LOOP_DETECTED` after three attempts. Do not keep waking CTO or agents for the same root cause. Stale recovery cards after a Done issue are `STALE_RECOVERY_CARD`; they are Paperclip cleanup work and must not override verified target-host results or bypass trading safety.

To record verified manual target-host resolution:

`curl -s -X POST http://127.0.0.1:8080/paperclip/issue-runner/manual-resolution; echo`

This is auditable Paperclip state only. It does not approve trades, enable live trading, change risk, or bypass preflight.

## Paperclip vs Trading Blockers

Use `/paperclip/preflight` fields `paperclip_blockers`, `trading_blockers`, `live_blockers`, and `non_critical_warnings`.

`CODEX_MANUAL_RESOLUTION` is a non-critical Paperclip warning if runtime and target-host verification pass. `RUNTIME_MISMATCH` and `BLOCKED_WRONG_PROJECT_ROOT` are trading blockers. `LIVE_APPROVAL_CODE_MISSING` blocks live review only and does not block paper diagnostics.

## Correct Codex Directory Check

Preflight blocks if the runtime is not under `/root/nse-trading-engine`. A run from `/opt/paperclipai` or another directory is `BLOCKED_WRONG_PROJECT_ROOT`.

## Safe Shutdown

Use `./enginectl.sh stop`. Confirm port 8080 is no longer serving the engine before maintenance. Never stop by enabling live flags.

## Preflight Command

`curl -s http://127.0.0.1:8080/paperclip/preflight; echo`

Expected fields include `calendar_status`, `provider_status`, `fresh_symbols_count`, `eligible_symbols_count`, `paperclip_runtime_status`, `agent_health_summary`, `paper_auto_approval_status`, `live_readiness_status`, `final_preflight_status`, and `blockers`.

## One-Shot Dhan Diagnostic

Dry run:

`venv/bin/python scripts/dhan_ltp_once.py --dry-run`

Forced live check during an actual market session only:

`venv/bin/python scripts/dhan_ltp_once.py --execute --force`

Exit code 0 requires a non-empty normalized live probe and reports `diagnostic_status=DHAN_LTP_READY`. Auth, empty/entitlement data, cooldown/rate-limit, stale-cache, mapping, market-session, and provider failures return a non-zero semantic exit. Do not repeat forced diagnostics during cooldown.

Core LTP-and-candle hydration during an actual market session only:

`venv/bin/python scripts/dhan_data_once.py --execute --force`

Exit code 0 requires status exactly `CORE_DATA_READY`; partial, stale, empty, auth, cooldown, or provider failure remains non-zero.

Read-only market and Final30 audit:

`nse-market-open-validation --paper --audit-only`

Explicit controlled provider/Final30 hydration and validation:

`nse-market-open-validation --paper --hydrate-and-validate`

Neither mode starts a PAPER runtime or enables auto-approval.

## War Room Start Sequence

1. Confirm preflight is clear.
2. `curl -s -X POST http://127.0.0.1:8080/paperclip/war-room/session/start; echo`
3. `curl -s -X POST http://127.0.0.1:8080/paperclip/war-room/cycle/run; echo`
4. Review decision-board.

## Paper Auto-Approval Start Rules

Paper auto-approval is OFF by default. It may only be started if all gates pass: PAPER mode, live flags false, market open, provider OK or fresh cache fallback, eligible symbols present, no stale session, risk/compliance/scope pass, position monitor ready, candidate valid, and Paperclip runtime healthy.

## Live Readiness Review

Run:

`curl -s http://127.0.0.1:8080/paperclip/live-readiness; echo`

Accept only `LIVE_REQUIRES_OPERATOR_APPROVAL` for review. This still does not enable live trading.

## When Not To Trade

Do not trade on exchange holidays, weekends, outside session, unknown calendar, rate limit cooldown without fresh cache, empty/stale cache, provider errors, stale war-room sessions, active kill switch, failed risk/compliance/scope, agent health blocked, Paperclip runtime mismatch, unresolved open positions, or missing explicit live approval.

## Emergency Stop

Use the kill switch endpoint or CLI. Confirm `risk_report` shows kill switch blocked and preflight reports blocked before any further action.

## Final Approval Checklist For Tomorrow

1. Actual NSE trading day and `MARKET_OPEN`.
2. Fresh Dhan LTP returns valid prices.
3. `eligible_symbols_count > 0`.
4. Preflight clear.
5. Paper cycle produces a valid candidate.
6. Risk limits unchanged.
7. Paper auto-approval intentionally reviewed.
8. Live readiness returns only `LIVE_REQUIRES_OPERATOR_APPROVAL`.
9. Operator explicitly acknowledges real-money risk.
10. Live flags are changed only by a separate explicit command.
