# Runtime Integration Control Plane — IP1 Report

## 1. Final Verdict: **IMPLEMENTED**

## 2. Files Added
- `app/runtime_integration_control_plane.py`
- `scripts/runtime_integration_check.py`
- `tests/test_runtime_integration_control_plane.py`

## 3. Files Changed
None. Zero existing files modified.

## 4. Existing Behavior Changed?
**No.** This is a pure read-only addition. No existing modules, scripts, or behavior were modified.

## 5. Integration Components Implemented

| Component | Module | Collector |
|-----------|--------|-----------|
| runtime_truth_graph | `app/runtime_truth_graph.py` | `component_from_runtime_truth()` |
| provider_data_contract | `app/provider_data_contract.py` | `component_from_provider_contract()` |
| verified_final30_snapshot | `app/verified_final30_snapshot.py` | `component_from_final30_snapshot()` |
| auto_healer_action_graph | `app/auto_healer_action_graph.py` | `component_from_auto_healer_report()` |
| runtime_checkpoint | `app/runtime_checkpoint.py` | `component_from_checkpoint_resume_plan()` |
| decision_schemas | `app/decision_schemas.py` | `_component_from_decision_schemas()` |
| ltp_derived_candles | `app/ltp_derived_candles.py` | `component_from_ltp_fallback_report()` |
| paper_execution_lifecycle | `app/paper_execution_lifecycle.py` | `component_from_paper_execution_lifecycle()` |
| decision_journal | `app/decision_journal.py` | `component_from_decision_journal_report()` |

## 6. Master Report Implemented?
**Yes.** `collect_runtime_integration_report()` in `app/runtime_integration_control_plane.py`.

## 7. Master next_safe_action Priority Implemented?
**Yes.** `compute_master_next_safe_action()` implements a deterministic priority-ordered list:

1. `runtime_truth_graph` BLOCKED → `FIX_PAPER_SAFETY_FLAGS`
2. `runtime_truth_graph` BLOCKED → `RUN_PROVIDER_HYDRATION`
3. `provider_data_contract` BLOCKED → `FIX_DHAN_AUTH`
4. `provider_data_contract` BLOCKED → `RUN_PROVIDER_HYDRATION`
5. `verified_final30_snapshot` BLOCKED → `RUN_FINAL30_DISCOVERY`
6. `verified_final30_snapshot` PARTIAL → `RUN_FINAL30_HYDRATION_OR_REPLACEMENT`
7. `runtime_checkpoint` BLOCKED → `HALT_RESUME_BLOCKED`
8. `runtime_checkpoint` NOT_AVAILABLE → `NO_NEW_ENTRIES_SESSION_CLOSED`
9. `paper_execution_lifecycle` BLOCKED → `HEAL_FAST_MONITOR`
10. `paper_execution_lifecycle` PARTIAL → `REVIEW_PAPER_EXIT_REQUIRED`
11. `auto_healer_action_graph` PARTIAL → `DRY_RUN_AUTO_HEALER`
12. `decision_journal` PARTIAL → `DRY_RUN_JOURNAL_CLEANUP`

`ltp_derived_candles` remains advisory in IP1 and does not drive the master
next action when native critical gates are already ready.

## 8. PAPER Entry Gating Implemented?
**Yes.** `paper_entry_allowed` is true only if all critical components are ready:
- RuntimeTruthGraph allows entry
- Provider usable
- Final30 locked and trade-data ready
- Checkpoint does not block
- Paper execution lifecycle does not report position/monitor/exit risk
- No unsafe live flags

No-position lifecycle evidence is treated as “no execution blocker,” not as
standalone paper-entry permission.

## 9. LTP Fallback Advisory Integration Implemented?
**Yes.** `component_from_ltp_fallback_report()` reads `LtpDerivedCoverageReport` and classifies:
- `READY` if fallback is sufficient (`can_use_fallback=True`, `usable_for_paper_count > 0`)
- `PARTIAL` if some candles exist but insufficient
- `NOT_AVAILABLE` if no samples or quality insufficient

Report `should_use_ltp_derived_fallback` is set when LTP component is READY.

## 10. Paper Execution Lifecycle Integration Implemented?
**Yes.** `component_from_paper_execution_lifecycle()` handles:
- `NO_POSITION` → READY as lifecycle-clean only; it does not create paper-entry permission by itself
- `ENTRY_CONFIRMED` / `POSITION_OPEN_MONITORED` → READY (entry blocked)
- `MONITOR_STALE` → BLOCKED with exit attention
- `EXIT_REQUIRED` → PARTIAL with review action; IP1 never executes paper exits
- `EXITED_CLEAN` → READY
- `LIFECYCLE_BLOCKED` → BLOCKED

## 11. Decision Journal Integration Implemented?
**Yes.** `component_from_decision_journal_report()` combines `DecisionJournalReport` and `LearningCleanupReport`:
- Clean → READY
- Minor issues (≤5 events, ≤50 learning) → READY with warnings
- High noise (>20 events, >200 learning) → PARTIAL with cleanup action
- Moderate → READY

Journal does not block entry unless configured critical.

## 12. CLI Added?
**Yes.** `scripts/runtime_integration_check.py` with three modes:
```bash
env PYTHONPATH=. venv/bin/python scripts/runtime_integration_check.py --json
env PYTHONPATH=. venv/bin/python scripts/runtime_integration_check.py --human
env PYTHONPATH=. venv/bin/python scripts/runtime_integration_check.py --dry-run
```

## 13. Runtime Data Writes?
**No.** Zero writes to `data/*` files. All collectors are read-only.

## 14. Tests Run
```bash
pytest -q tests/test_runtime_integration_control_plane.py
pytest -q tests/test_runtime_truth_graph.py tests/test_provider_data_contract.py tests/test_verified_final30_snapshot.py tests/test_auto_healer_action_graph.py tests/test_runtime_checkpoint.py tests/test_decision_schemas.py tests/test_ltp_derived_candles.py tests/test_paper_execution_lifecycle.py tests/test_decision_journal.py
pytest tests/ -k "runtime_integration or runtime_truth or provider_data_contract or verified_final30 or auto_healer_action or runtime_checkpoint or decision_schema or ltp_derived or paper_execution_lifecycle or decision_journal" -q
python -m compileall -q app scripts tests
```

## 15. Safety Confirmation
- Existing CP9 lifecycle files may be modified by Codex review if required to preserve no-false-entry safety
- No live trading flags enabled
- No broker/risk/Dhan/AgentBridge files touched (verified via `git diff`)
- Runtime data files are not intentionally modified by IP1; existing worktree data diffs must not be staged
- No network calls
- All component collectors use safe `UNKNOWN`/`BLOCKED` for missing/corrupt inputs
- Paper entry gating is strict (all critical gates must pass)

## 16. Data Files Staged?
**No.**

## 17. Commit Needed?
**No.** Awaiting Codex review per AGENTS.md.

## 18. Exact Next Command for Codex Review
```bash
git status --short
git diff --stat
git diff --name-only | grep -E '(^data/|^\.env|agent_bridge\.py|paper_broker\.py|risk_engine\.py|dhan_broker\.py|kill_switch\.py)' && echo "REVIEW_SAFETY_FILES" || echo "NO_FORBIDDEN_SAFETY_DIFFS"
```
