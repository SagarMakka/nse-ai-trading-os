# CP7: Typed Decision Schemas — Final Report

## Summary

CP7 introduces a set of 9 typed decision schemas and 9 conversion helpers that
produce structured, JSON-serializable gate decisions for every stage of the
paper-trading pipeline. Each schema carries `blocker_code` (machine truth),
`reason_code`, `human_message`, `blockers`, `warnings`, `evidence`, and
`next_safe_action` — enabling consistent audit trails and operator diagnostics.

## Files

| File | Lines | Role |
|------|-------|------|
| `app/decision_schemas.py` | 888 | 9 schemas + 9 conversion helpers + JSON serializer |
| `scripts/decision_schema_check.py` | ~200 | CLI: `--json` / `--human` builds decisions from local state |
| `tests/test_decision_schemas.py` | ~700 | 50 tests across all schemas + cross-cutting |

## Schemas Implemented

| # | Decision | Key Fields |
|---|----------|------------|
| 1 | `ProviderDecision` | provider_ready, ltp/candle counts, cooldown, budget_blocked |
| 2 | `Final30Decision` | lock_status, trade_data_ready_count, allowed_for_strategy |
| 3 | `StrategyDecision` | strategy_status, symbol, direction, can_pass_to_risk |
| 4 | `RiskDecision` | risk_status, notional, can_pass_to_agent_bridge |
| 5 | `AgentBridgeDecision` | bridge_status, signed_verdict_ok, can_pass_to_paper_broker |
| 6 | `PaperOrderDecision` | order_status, is_live_path_touched |
| 7 | `FastMonitorDecision` | monitor_status, open_positions_count, heartbeat_age |
| 8 | `AutoHealerDecision` | action_name, action_verdict, dry_run, state_changed |
| 9 | `FinalRuntimeDecision` | final_verdict, can_trade_now, source_components |

## Conversion Helpers

| Helper | Input | Produces |
|--------|-------|----------|
| `provider_decision_from_contract()` | ProviderSummaryContract / dict | ProviderDecision |
| `final30_decision_from_snapshot()` | snapshot object / raw facts | Final30Decision |
| `strategy_decision_from_candidate()` | raw dict + kwargs | StrategyDecision |
| `risk_decision_from_risk_result()` | raw dict + kwargs | RiskDecision |
| `agent_bridge_decision_from_bridge_result()` | raw dict + kwargs | AgentBridgeDecision |
| `paper_order_decision_from_order_result()` | raw dict + kwargs | PaperOrderDecision |
| `fast_monitor_decision_from_status()` | raw dict + kwargs | FastMonitorDecision |
| `auto_healer_decision_from_action_report()` | ActionReport / dict | AutoHealerDecision |
| `final_runtime_decision_from_runtime_truth()` | RuntimeTruthGraph + sub-decisions | FinalRuntimeDecision |

## Design Decisions

- **Composition over inheritance**: `DecisionBase`-like common fields duplicated
  per schema (JSON-safe via `dataclasses.asdict`)
- **Tolerant conversions**: All helpers gracefully handle `None`, missing keys,
  and corrupt input without crashing
- **`blocker_code` is machine truth**: Always a stable string; `human_message`
  is display-only
- **Unknown/missing inputs → safe blocked/unknown output**: Never a false
  ALLOWED
- **`is_live_path_touched` default `False`**: Triggers warning if ever `True`
- **No network/filesystem calls**: Pure data transformations

## Test Coverage

- **53 tests** across 11 test classes
- Covers every schema, all conversion helpers, safety compliance, and JSON
  serialization
- `final_runtime_decision_from_runtime_truth`: outputs UNKNOWN with no input,
  ignores None sub-decision kwargs, aggregates blockers/warnings from all
  sub-decisions

## Safety

- No changes to `agent_bridge.py`, `paper_broker.py`, `risk_engine.py`,
  `dhan_broker.py`, `kill_switch.py`
- Schema conversions are pure and do not read or write runtime data files
- CLI reads local runtime JSON files in read-only mode and does not write runtime data
- No network calls, no broker imports, no Dhan API access
- No `.env` access
- All conversion results are read-only outputs

## Test Results

```
53 passed
```

Combined CP5+CP6+CP7: **163 tests passing**.
