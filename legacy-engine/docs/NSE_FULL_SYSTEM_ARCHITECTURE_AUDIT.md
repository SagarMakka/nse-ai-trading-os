# NSE Full System Architecture Audit

Generated: 2026-07-02

Scope: PAPER-only startup-to-EOD runtime flow for `/root/nse-trading-engine`.
This document intentionally excludes `.env`, credentials, auth headers, and raw
runtime dumps.

## 1. High-Level System Map

The engine is a PAPER trading runtime with five control layers:

1. Operator entrypoints in `/usr/local/bin` and `scripts/`.
2. Provider and Final30 data gates in `app/dhan_market_data.py`,
   `app/provider_readiness.py`, `app/final30_hydration.py`,
   `app/trade_data_readiness.py`, and `app/verified_final30_snapshot.py`.
3. Canonical truth and startup control in `app/runtime_truth_graph.py`,
   `app/runtime_integration_control_plane.py`,
   `app/morning_acceptance.py`, `app/startup_resume_planner.py`, and
   `app/runtime_checkpoint.py`.
4. Healing and recovery planning in `app/auto_healer_action_graph.py`,
   `app/auto_healer.py`, `app/recovery_playbooks.py`, and
   `app/auto_healer_intelligence/`.
5. PAPER execution in `scripts/paper_session_loop.py`, `app/risk_engine.py`,
   `app/agent_bridge.py`, `app/paper_broker.py`, `app/position_manager.py`,
   `app/position_monitor.py`, and `app/paper_execution_lifecycle.py`.

Valid terminal/operator states are:

- `READY_FOR_PAPER_RUNTIME`
- `SYSTEM_READY_NO_VALID_SETUP`
- `GENUINE_PAPER_TRADE_ACTIVE`
- `TRUE_EXTERNAL_PROVIDER_BLOCKER`
- `SESSION_CLOSED_CLEAN`

## 2. Exact Startup Call Graph

`nse-start`:

1. `/usr/local/bin/nse-start`
2. `scripts/daily_start.py`
3. root and venv checks
4. sanitized credential presence/expiry check; no credential values should be
   printed
5. force PAPER mode via `mode_state.json`
6. verify live flags:
   `TRADING_MODE=PAPER`, `LIVE_NOT_ALLOWED=true`,
   `dhan_live_order_enabled=false`, `allow_live_trading=false`
7. legacy runtime cleanup check
8. daily session rollover for date-scoped files
9. EOD reconcile
10. stale paper position check
11. engine restart and local health checks
12. optional Dhan canary and Monday validation
13. Final30/adaptive universe status
14. `scripts/status_summary.py`
15. `app.morning_acceptance.safe_collect_morning_acceptance_report`
16. `launch_paper_session_if_safe` only when all gates allow it
17. `arm_paper_auto_approval_after_startup` only after gates pass
18. `arm_market_open_supervisor` for pre-market/closed waiting flow

In this audit session `nse-start` was not run because the repo-level safety
rules for this operator session explicitly forbid it.

## 3. Exact Market-Open Call Graph

`scripts/market_open_supervisor.py`:

1. verify PAPER safety flags
2. calendar check
3. return `SESSION_CLOSED_CLEAN` after close when flat
4. `cleanup_legacy_runtime`
5. `duplicate_session_blocker`
6. stale/open position restart guard
7. bounded core provider warmup via `warmup_market_data`
8. provider readiness via `provider_readiness_state`
9. build active universe when provider is validation-usable but Final30 is not
   locked
10. bounded candle repair for LTP-only provider gaps
11. Final30 lock check
12. Final30 trade-data repair via `hydrate_or_replace_final30`
13. post-repair verified snapshot and runtime integration refresh
14. arm date-scoped paper auto-approval
15. start canonical paper session only after gates pass and no open-position
   restart blocker exists

## 4. Provider LTP/Candle Data Flow

`app/dhan_market_data.py` owns Dhan HTTP calls and local caches:

- LTP endpoint: `https://api.dhan.co/v2/marketfeed/ltp`
- candle endpoint: `https://api.dhan.co/v2/charts/intraday`
- LTP cache: `data/dhan_ltp_cache.json`
- candle cache: `data/dhan_candle_cache.json`
- provider state: `data/dhan_provider_state.json`
- provider snapshot: `data/dhan_market_snapshot.json`

Important protections:

- request timeout and cooldown are configured in `_settings()`
- auth failures are sanitized and classified
- token-change after auth failure can clear/bypass auth cooldown
- cache merge preserves per-symbol `price_timestamps`
- provider states are normalized by `app/provider_readiness.py`
- cache-only/stale-cache states are not tradable truth
- Final30 absence must not downgrade a proven provider to global-down

## 5. Final30 Lock Flow

Final30 ownership is split:

- `app/adaptive_universe.py` builds bounded active universe candidates.
- `app/universe_discovery.py` reads and reports lock state.
- `app/final30_hydration.py` repairs locked Final30 trade data.
- `app/trade_data_readiness.py` evaluates per-symbol readiness.
- `app/verified_final30_snapshot.py` builds the authoritative strategy/agent
  ready snapshot.

Lock is current-day only. Previous-day lock files must be stale context, not
tradable truth.

## 6. Final30 Trade-Data Readiness Flow

`final30_trade_data_status()` requires, per symbol:

- normalized symbol
- current-day fresh LTP
- current-day fresh candles
- required candle count
- security-id mapping unless explicitly running bounded diagnostic mode

Aggregate statuses:

- `FINAL30_TRADE_DATA_READY`: ready count >= threshold, default 20
- `FINAL30_DATA_PARTIAL`: some ready, below threshold
- `FINAL30_NOT_TRADE_READY`: zero ready symbols

Repair:

1. bounded LTP refresh for stale/missing LTP
2. bounded candle hydration for locked Final30 symbols
3. bounded replacement from active universe or pulse pools
4. no full NSE scan in repair/display paths

## 7. Verified Snapshot Ownership

`app/verified_final30_snapshot.py` is the authoritative trade-data snapshot for
strategy and Agent Bridge readiness. It combines:

- current-day Final30 lock
- LTP cache
- candle cache
- provider summary contract
- security-id mapping

Snapshot states include lock missing, provider unavailable, data partial, not
trade ready, and trade-data ready.

## 8. Runtime Truth Hierarchy

Canonical truth comes from `RuntimeTruthGraph`:

1. paper safety flags and runtime unsafe flags
2. blocking runtime contradictions
3. clean closed session with no open positions
4. provider auth/provider failures
5. Final30 trade-data blockers
6. fast monitor stale while positions are open
7. provider not ready/yellow no setup
8. Final30 not locked/yellow no setup
9. risk paper-entry gate
10. green paper-entry allowed

The ordering was hardened in this audit: `SESSION_CLOSED_CLEAN` now overrides
post-close provider/Final30 repair blockers after safety and contradiction
checks, so post-close stale data is historical context, not the top action.

## 9. Runtime Integration Hierarchy

`app/runtime_integration_control_plane.py` merges:

- runtime truth graph
- provider data contract
- verified Final30 snapshot
- auto-healer dry-run action graph
- runtime checkpoint
- LTP fallback
- provider fallback
- paper execution lifecycle
- decision journal
- decision schemas

If final status is `SESSION_CLOSED_CLEAN`, integration collapses blockers to
`SESSION_CLOSED`, disables start/resume/heal, and moves historical data blockers
to warnings.

## 10. Auto-Healer Decision Hierarchy

`app/auto_healer_action_graph.py` maps canonical truth to bounded safe actions:

- provider auth -> auth recovery
- provider warmup -> provider warmup
- Final30 no data -> hydration
- Final30 partial -> replacement/repair
- duplicate session -> duplicate session recovery
- fast monitor stale -> monitor recovery
- closed session -> closed session state repair or no action
- runtime contradiction -> fail-closed review/recovery

Dry-run output is explicitly `DRY_RUN_ONLY` and must not be treated as a real
fix.

## 11. Paper Session Lifecycle

`scripts/paper_session_loop.py` owns the intraday loop:

1. acquire single session lock
2. start background monitor
3. enforce PAPER/live flags each cycle
4. block corrupt critical state files
5. close/reconcile after market close
6. continue monitoring open positions even when provider entry gates block new
   entries
7. maintain Final30 trade data before strategy execution
8. block new entries during EOD window
9. run strategy cycle
10. risk validate
11. Agent Bridge approval
12. paper broker transaction
13. append heartbeat and state
14. stop monitor and suspend auto-approval on clean flat stop

## 12. Strategy To Paper Broker Execution Path

Execution path:

`cycle_run` -> `risk_engine.validate` -> `agent_bridge.approve_candidate_and_execute` -> `paperclip_agent_bridge_gate.check_bridge_gate` -> `paper_broker.place_order`.

Non-negotiable gates:

- market open
- PAPER mode
- current validated lock symbol
- no stop-loss breach block
- not EOD no-new-entry window
- max trades/open positions/exposure/risk
- stop loss and target present and side-valid
- Agent Bridge approval and nonce/gate checks
- paper broker preflight
- transaction lock
- post-write verification that no live path or credentials flags are true

## 13. Position Monitor And EOD Square-Off Flow

`app/position_monitor.py` owns fast monitoring:

- open positions use 0.5s target loop
- heartbeat goes to `position_monitor_heartbeat.json`
- LTP refresh is bounded to open symbols plus current Final30, max 40
- stale monitor blocks new entries

`app/position_manager.py` owns exits and EOD square-off:

- duplicate exit attempts are blocked
- SL/target exits update order and position state
- EOD force close requires fresh exit prices
- EOD writes audit and daily realized PnL
- no live broker path is used

## 14. Daily Rollover And State Ownership

`scripts/daily_start.py` rolls date-scoped files once per trading day and
archives previous state into `daily_runtime_state_archive_<date>.json`.
Rollover creates a non-tradable Final30 placeholder until current-day discovery
or validation completes.

## 15. Data File Ownership Table

| File | Owner | Writers | Readers | Scope | Failure behavior |
| --- | --- | --- | --- | --- | --- |
| `final_30_today.json` | Final30/adaptive universe | `daily_start`, `final30_hydration`, discovery | truth, watch, snapshot, session | current day | stale date blocks entries |
| `dhan_ltp_cache.json` | Dhan data provider | `dhan_market_data` | readiness, monitor, Final30 | current/fresh cache | stale/missing blocks entry |
| `dhan_candle_cache.json` | Dhan data provider | `dhan_market_data` | Final30 readiness, truth | current/fresh cache | stale/missing triggers repair |
| `dhan_market_snapshot.json` | provider diagnostics | provider/status paths | truth/snapshot | current provider evidence | partial/not ready |
| `dhan_provider_state.json` | provider backoff | provider calls | provider readiness | current cooldown/auth state | explicit external blocker |
| `paper_session_state.json` | paper session loop/daily rollover | session loop, daily start | truth/watch/integration | current session | stale closed handled by EOD/truth |
| `paper_session_stop.json` | paper session loop | stop request | session loop | current request | stop session only |
| `orders.json` | paper broker/position manager | paper broker, exits | risk, lifecycle, watch | historical/current | critical corruption blocks |
| `positions.json` | paper broker/position manager | paper broker, monitor/EOD | risk, monitor, watch | historical/current | critical corruption blocks |
| `daily_state.json` | risk/session/EOD | risk, daily rollover, EOD | risk/watch | current day | date mismatch rolls |
| `runtime_fingerprint.json` | runtime/API | runtime health | diagnostics | current runtime | diagnostic warning |
| `war_room_session.json` | war room/session | daily/session | dashboard/watch | current day | rolled preopen |
| `war_room_supervisor.json` | supervisor/daily | daily/supervisor | dashboard/watch | current day | rolled preopen |
| `war_room_decision_board.json` | war room | strategy/war room | dashboard | historical/current | diagnostic only |
| learning files | learning engine | learning/reporting | status/watch | historical | oversized warning |
| audit/journal files | audit/journal | many modules | diagnostics/reports | append/historical | oversized warning |

All JSON writes should go through `app/storage.py` locked atomic write helpers
unless the file is an append-only JSONL log.

## 16. Command Consistency Matrix

| Command | Canonical role | Must agree on |
| --- | --- | --- |
| `nse-paper-watch --once` | human live/status dashboard | final status, primary blocker, next action |
| `nse-market-open-validation --paper --no-auto-approval` | market-open validation | provider/Final30/session gates |
| `scripts/runtime_integration_check.py --json` | master integration report | final status, blocker, action |
| `scripts/runtime_truth.py --json` | canonical truth graph | verdict, safety, provider, Final30, EOD |
| `scripts/morning_acceptance_check.py --json` | one-command startup acceptance | start/resume/should-not-start |
| `scripts/paper_execution_lifecycle_check.py --json` | order/position/monitor lifecycle | open positions, monitor, exit attention |
| `scripts/status_summary.py` | broad status summary | operator-ready status |

Post-audit verification on 2026-07-02 after market close:

- runtime truth: `CLOSED_SESSION_NO_NEW_ENTRIES`
- runtime integration: `SESSION_CLOSED_CLEAN`
- morning acceptance: `SESSION_CLOSED_CLEAN`
- paper watch: `SESSION_CLOSED_CLEAN`
- primary blocker/action: `SESSION_CLOSED` / no new entries

## 17. Critical Invariants

Startup:

- pre-market cannot open entries
- `nse-start` must roll date-scoped state and arm supervisor
- stale previous-day locks cannot be current truth
- paper session cannot start before provider, Final30, and trade-data gates pass
- `nse-start-now` is fallback, not daily dependency

Provider:

- strategy readiness needs fresh LTP and fresh candles
- per-symbol timestamps override stale cache-level timestamp
- cache fallback is not tradable truth
- LTP-only gaps trigger bounded candle hydration
- candle-ready/LTP-stale gaps trigger bounded LTP refresh
- provider auth/rate/entitlement failures are explicit and sanitized
- no full NSE scan in display or repair

Final30:

- lock must be current day
- lock status and trade-data readiness are separate
- ready threshold is >= 20 by default
- verified snapshot is authoritative
- bad symbols are replaced only from bounded active/pulse pools

Runtime truth:

- safety flags and runtime contradictions fail first
- session closed clean overrides post-close provider/Final30 repair actions
- new-entry readiness and open-position monitoring are separate
- no false green on stale evidence

Auto-healer:

- dry-run is not a real fix
- no action/not applicable requires no safe bounded action
- external blockers remain explicit

Execution:

- no paper order without strategy candidate, risk approval, Agent Bridge approval
- no duplicate open position for same symbol/side
- no duplicate exit
- stop loss and target required
- fast monitor must be fresh with open positions
- EOD square-off is idempotent and PAPER-only

Operator:

- status commands must be bounded
- missing diagnostics become warnings
- commands must not print credentials
- primary blocker and next action must agree

## 18. Historical Failure Classes And Prevention Points

LTP fresh/candles missing:
`market_open_supervisor._run_bounded_candle_repair_if_needed`,
`final30_hydration.hydrate_or_replace_final30`, and
`trade_data_readiness.final30_trade_data_status`.

Candles fresh/LTP stale:
`final30_hydration._refresh_ltp_if_needed`.

Final30 not locked:
`runtime_truth_graph`, `verified_final30_snapshot`, and
`market_open_supervisor` block session start.

Final30 locked but 0/20:
`final30_trade_data_preflight`, verified snapshot, runtime integration, and
auto-healer hydration action.

Provider partial/global-down misclassification:
`provider_readiness.provider_snapshot` separates provider evidence from Final30
availability and cache fallback.

Auto-healer no-op while repair exists:
`auto_healer_action_graph.choose_action` maps Final30/provider blockers to
bounded actions and dry-run status is explicit.

Startup requiring manual fallback:
`daily_start` arms market-open supervisor and `market_open_supervisor` performs
bounded repair before session start.

Session starts before gates:
`launch_paper_session_if_safe`, morning acceptance, and market-open supervisor
gate start.

Duplicate session/order/exit:
session lock, `duplicate_session_blocker`, paper transaction lock, duplicate
candidate checks, and position-manager duplicate exit flags.

Post-entry Final30 degradation:
runtime integration permits monitored open-position lifecycle while blocking
new entries.

Session closed but stale Final30:
hardened in this audit. Runtime truth and paper-watch now keep the closed
session as primary truth/action.

Large runtime files:
runtime integration reports oversized learning/audit files as warnings. Further
compaction is a remaining operational/performance item.

## 19. Slow/Hanging Paths

Potentially slow paths:

- command-level aggregation that reads large learning/audit JSON files
- provider cache and market snapshot scans
- security-id master lookup when not using bounded diagnostic mode
- concurrent diagnostics contending on storage locks
- live provider HTTP calls when run by startup/supervisor

Existing mitigations:

- paper-watch Final30 diagnostics use bounded cache-only security-id mode
- market-open repair is limited to active/Final30 symbols
- provider calls use timeouts/cooldowns
- storage uses file locks and critical-state health
- runtime integration reports oversized files

Observed during this audit:

- `nse-paper-watch --once` completed in about 7.6s when run alone after fixes.
- Concurrent diagnostics can exceed 30s due shared locked reads; avoid treating
  concurrent operator diagnostics as the normal latency target.

## 20. Golden State Machine

| State | Previous | Required evidence | Forbidden evidence | Next safe action |
| --- | --- | --- | --- | --- |
| `PRE_MARKET_SAFE` | none/rollover | PAPER flags safe, market closed/preopen | live flags true | wait/arm supervisor |
| `PREMARKET_ARMED` | pre-market safe | supervisor armed | duplicate supervisor | wait for open |
| `MARKET_OPEN_DETECTED` | premarket armed | calendar market open | session closed clean | provider warmup |
| `PROVIDER_WARMING_UP` | open detected | provider not ready, no hard external blocker | fake readiness | bounded warmup |
| `PROVIDER_CORE_DATA_READY` | warming up | fresh usable LTP/candles or validation usable | stale cache-only truth | Final30 discovery |
| `FINAL30_DISCOVERY_RUNNING` | provider ready | bounded active universe | full NSE scan | lock Final30 |
| `FINAL30_LOCKED` | discovery | current-day 30-symbol lock | stale/previous date | trade-data preflight |
| `FINAL30_TRADE_DATA_REPAIRING` | locked | ready count < threshold, safe repair exists | live/order path | bounded hydrate/replace |
| `FINAL30_TRADE_DATA_READY` | repairing/locked | ready count >= threshold | stale evidence | allow session start |
| `PAPER_SESSION_START_ALLOWED` | trade data ready | morning acceptance and integration allow start | open-position restart blocker | start canonical session |
| `PAPER_SESSION_RUNNING` | start allowed | session lock/heartbeat | duplicate session | strategy cycle |
| `SYSTEM_READY_NO_VALID_SETUP` | running | gates pass, no valid strategy | fake signal | monitor/retry |
| `PAPER_ORDER_PLACED` | running | strategy/risk/bridge/broker pass | duplicate order/live path | monitor position |
| `POSITION_OPEN_MONITORED` | order placed | open position, fast monitor healthy | stale monitor | monitor exits |
| `NEW_ENTRIES_BLOCKED_POSITION_OPEN` | position open | max/open position or degraded new-entry gate | unprotected open position | monitor only |
| `EOD_NO_NEW_ENTRIES` | running/open | no-new-entry cutoff | new paper entry | monitor/exits |
| `EOD_FORCE_SQUAREOFF` | EOD window | force-exit cutoff, open positions, fresh exit price | missing price | square off or review |
| `SESSION_CLOSED_CLEAN` | EOD/no positions | flat, closed status, market closed/cutoff | open positions | no new entries |
| `TRUE_EXTERNAL_PROVIDER_BLOCKER` | provider/repair | auth/rate/entitlement/provider hard blocker | local repair available | wait/fix external |
| `TRUE_BLOCKED_SAFETY` | any | unsafe live flags/contradictions/corrupt critical state | green status | halt/review |

## 21. Remaining Risks

- `scripts/daily_start.py` includes credential update helpers and `.env`
  handling. It must remain carefully reviewed because operator rules forbid
  printing or exposing credentials.
- Some operator commands still read large JSON files; compaction/rotation of
  large learning/audit files remains advisable.
- Concurrent diagnostics can contend on storage locks and should not be used as
  the latency baseline.
- True Dhan auth, entitlement, IP allowlist, rate-limit, and network outages
  remain external blockers.
- Market-open behavior was audited offline and by read-only diagnostics only;
  no live startup run was performed in this safety-constrained session.

## 22. Changes From This Audit

Code-owned defect found:

After a clean closed session, canonical truth and `nse-paper-watch` could still
promote Final30 hydration as the top operator action. This made commands
disagree: integration/morning acceptance said session closed, while paper-watch
reported Final30 repair as primary.

Permanent fix:

- `RuntimeTruthGraph` now treats `SESSION_CLOSED_CLEAN` as the canonical
  operational state after safety and contradiction checks.
- canonical closed-session blockers collapse to `SESSION_CLOSED`.
- paper-watch bounded integration summary returns `SESSION_CLOSED_CLEAN` when
  flat/closed.
- paper-watch auto-healer display no longer shows Final30 hydration as the
  closed-session next data action.

Regression tests:

- closed session overrides post-close Final30 repair blocker
- canonical blockers collapse to `SESSION_CLOSED`
- paper-watch bounded summary returns session-closed status/action and does not
  recommend Final30 hydration after close

