# Startup Orchestration Redesign

## 1. Current fragmented startup flow

The current startup stack has multiple modules that independently infer readiness:

- `nse-start` runs `scripts/daily_start.py`. It performs safety checks, rollover, engine restart, canary/status summary, morning acceptance, paper session launch, paper auto-approval, and market-open supervisor arming.
- `nse-start-now` runs `scripts/morning_start_now.py`. It has its own phased workflow for safety, environment, credentials, Final30, provider hydration, auto-healer, and paper session start.
- `scripts/market_open_supervisor.py` loops at market open, performs provider warmup, active-universe discovery, Final30 repair, auto-approval, and session start.
- `scripts/market_open_validation.py` builds a validation report and can perform Final30/provider refreshes while also embedding auto-healer output and canonical-truth overlays.
- `app/runtime_truth_graph.py`, `app/runtime_integration_control_plane.py`, `app/morning_acceptance.py`, `app/startup_resume_planner.py`, `app/auto_healer.py`, and `scripts/paper_watch.py` each rank blockers and next actions.

These layers share facts but not one state machine. The same evidence can produce different primary blockers and commands. In the Phase 0 baseline, runtime integration reported `FINAL30_TRADE_DATA_INSUFFICIENT` and `RUN_FINAL30_HYDRATION_OR_REPLACEMENT`, while morning acceptance reported `PROVIDER_NOT_READY` and `RUN_PROVIDER_HYDRATION`.

## 2. Exact failure mode from 2026-07-03

Observed current-day facts:

- Market was open.
- PAPER mode safety was intact.
- `open_positions=0`.
- Final30 was `LOCKED` with 30 symbols.
- Fresh candles existed for the locked universe.
- Final30 LTP was stale or missing for all 30 symbols.
- `trade_data_ready_count` remained `0/20`.
- Provider evidence was overlaid as partial/not ready, even though the specific repairable gap was Final30 LTP freshness.
- Auto-healer surfaced `PARTIAL`/retry-style output instead of executing and verifying the bounded Final30 LTP repair path.
- Paper session stayed stopped.
- Operator guidance drifted toward manual follow-up instead of the system executing the known safe repair and revalidating.

The defect is architectural: the system classified the symptom at several layers, but no single owner selected the most specific bounded startup repair.

## 3. Required canonical state machine

Startup decisions must flow through one coordinator:

1. `PRE_MARKET_SAFE`
2. `PREMARKET_ARMED`
3. `MARKET_OPEN_DETECTED`
4. `PROVIDER_WARMING_UP`
5. `PROVIDER_READY`
6. `FINAL30_DISCOVERY_REQUIRED`
7. `FINAL30_DISCOVERY_RUNNING`
8. `FINAL30_LOCKED`
9. `FINAL30_TRADE_DATA_REPAIR_REQUIRED`
10. `FINAL30_TRADE_DATA_READY`
11. `PAPER_SESSION_START_ALLOWED`
12. `PAPER_SESSION_RUNNING`
13. `SYSTEM_READY_NO_VALID_SETUP`
14. `PAPER_ORDER_PLACED`
15. `POSITION_OPEN_MONITORED`
16. `NEW_ENTRIES_BLOCKED_POSITION_OPEN`
17. `EOD_NO_NEW_ENTRIES`
18. `EOD_FORCE_SQUAREOFF_REQUIRED`
19. `SESSION_CLOSED_CLEAN`
20. `TRUE_EXTERNAL_PROVIDER_BLOCKER`
21. `TRUE_BLOCKED_SAFETY`

Valid terminal operator states are:

- `PRE_MARKET_ARMED`
- `READY_FOR_PAPER_RUNTIME`
- `SYSTEM_READY_NO_VALID_SETUP`
- `GENUINE_PAPER_TRADE_ACTIVE`
- `TRUE_EXTERNAL_PROVIDER_BLOCKER`
- `SESSION_CLOSED_CLEAN`

Intermediate states such as `PROVIDER_PARTIAL_READY`, `FINAL30_TRADE_DATA_INSUFFICIENT`, `WAIT_RETRY`, `PARTIAL`, or `nse-start-now required` are not terminal success states when a bounded repair exists.

## 4. Evidence model

The coordinator evidence object must contain:

- trading date and market phase
- PAPER safety flags
- provider status and LTP/candle freshness counts
- Final30 lock status, symbol count, verified snapshot state, and trade-data counts
- open positions, monitor state, paper session state, and auto-approval state
- runtime contradictions separated from warnings
- external blocker evidence such as auth, cooldown, rate limit, entitlement, or endpoint failure
- stale evidence markers and command-source timestamps

Evidence must be read-only by default, bounded to Final30/active/pulse scopes, and sanitized.

## 5. Repair model

The coordinator chooses one repair action:

- `NONE`
- `WAIT_FOR_MARKET_OPEN`
- `RUN_PROVIDER_WARMUP`
- `RUN_FINAL30_DISCOVERY`
- `RUN_FINAL30_LTP_REFRESH`
- `RUN_FINAL30_CANDLE_HYDRATION`
- `RUN_FINAL30_TRADE_DATA_REBUILD`
- `RUN_FINAL30_REPLACEMENT`
- `REBUILD_VERIFIED_SNAPSHOT`
- `REFRESH_RUNTIME_TRUTH`
- `START_PAPER_SESSION`
- `RESUME_PAPER_SESSION`
- `BLOCK_NEW_ENTRIES_POSITION_OPEN`
- `MONITOR_OPEN_POSITION`
- `RUN_EOD_SQUAREOFF`
- `DO_NOT_START_SESSION_CLOSED`
- `REPORT_EXTERNAL_PROVIDER_BLOCKER`
- `OPERATOR_REVIEW_REQUIRED`

Repairs are bounded and revalidated after execution. Missing or contradictory facts fail closed. A true external provider blocker requires precise sanitized evidence.

## 6. Callers versus decision-makers

The coordinator becomes the decision-maker for startup readiness, primary blocker, next action, and repair action.

Callers should render or execute coordinator output:

- `daily_start.py`
- `market_open_supervisor.py`
- `morning_start_now.py`
- `market_open_validation.py`
- `paper_watch.py`
- `runtime_truth_graph.py`
- `runtime_integration_control_plane.py`
- `morning_acceptance.py`
- `auto_healer.py` / `recovery_playbooks.py`

Legacy fields remain for JSON compatibility, but their startup readiness values should be mapped from coordinator decisions.

## 7. Migration plan

1. Add `app/startup_coordinator.py` with pure evidence, decision, repair-action, serialization, and rendering APIs.
2. Add tests for the July 3 failure and state-machine transitions.
3. Wire runtime integration and morning acceptance to consume coordinator-compatible decisions first.
4. Wire validation/watch paths to display the coordinator decision and prevent contradictory next actions.
5. Replace market-open supervisor and `nse-start-now` repair selection with coordinator-selected repairs.
6. Make auto-healer delegate startup data repair classification to the coordinator.
7. Leave legacy JSON fields intact and map them from coordinator output.
8. Remove duplicate priority logic only after tests prove compatibility.

## 8. Compatibility plan for existing commands

- `nse-start` remains the normal operator command.
- `nse-start-now` remains a fallback, not a required daily step.
- `nse-market-open-validation --paper`, `nse-paper-watch --once`, runtime truth, morning acceptance, and integration reports must show the same primary blocker, next action, and repair action.
- Existing output fields such as `primary_blocker`, `next_safe_action`, `paper_entry_allowed`, `paper_runtime_allowed`, and `can_start_new_session` remain available.
- Legacy commands must not recommend manual `nse-start-now` when the coordinator has a safe bounded repair.

## 9. Tests to prove the redesign

Required regression and consistency coverage:

- July 3 locked-Final30, fresh-candle, stale/missing-LTP, `0/20` trade-data regression.
- Successful bounded Final30 LTP refresh transitions to `PAPER_SESSION_START_ALLOWED` or ready runtime.
- Failed LTP endpoint transitions to `TRUE_EXTERNAL_PROVIDER_BLOCKER` with `TRUE_EXTERNAL_DHAN_LTP_BLOCKER`.
- Provider warmup, Final30 discovery, candle hydration, replacement, session start gating, no-valid-setup, open-position monitoring, EOD clean close, and next-day rollover scenarios.
- Consistency matrix across paper watch, market-open validation, runtime truth, runtime integration, morning acceptance, auto-healer, startup control plane, and daily-start summaries.
- Boundedness tests proving watch/validation do not perform full security-id or full-instrument scans.
