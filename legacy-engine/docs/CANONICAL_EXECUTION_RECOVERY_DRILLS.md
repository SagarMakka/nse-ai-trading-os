# Canonical Execution Offline Recovery Drills

## Scope and safety boundary

Phase 2 validates only isolated `tmp_path` fixtures and external temporary
restore roots. No production runtime, API, monitor, provider, order path, or
production state root is used. These are test-backed recovery claims; they are
not market-runtime evidence.

The post-activation baseline restore command intentionally accepts only an
external backup root and an empty external destination. It verifies every
manifested member before copying it, uses exclusive destination creation, and
performs canonical status verification after the temporary restore. It has no
production restore mode.

## Drill matrix

| Drill | Isolated evidence |
| --- | --- |
| Missing, corrupt, schema-mismatched, generation-mismatched, or marker-mismatched canonical state | `tests/test_canonical_execution_store.py` status and fail-closed cases; `tests/test_execution_state_reconciliation_readiness.py` active-marker cases |
| Missing/corrupt activation marker, projection failure/divergence, attempted legacy JSON write, attempted silent fallback | `tests/test_canonical_execution_store.py`; `tests/test_execution_state_reconciliation_readiness.py` |
| Crash before SQLite commit, retry after commit, duplicate entry/exit, duplicate P&L, and `EXIT_PENDING` replay | `tests/test_canonical_execution_store.py`, `tests/test_execution_store.py`, and `tests/test_position_transition_owner.py` fault-injection and idempotency cases |
| WAL recovery and post-activation baseline backup | `tests/test_canonical_active_backup.py` (SQLite backup API with committed WAL pages) and canonical-store fixture tests |
| Stale lifecycle lease, PID reuse, stale monitor lease, and approval-generation mismatch | `tests/test_runtime_lifecycle_coordinator.py`, `tests/test_position_transition_owner.py`, and `tests/test_stale_auto_approval_lifecycle_residue.py` |
| Provider stale/unavailable, Dhan stale with valid Zerodha `ExitQuote`, and both providers unusable | `tests/test_provider_readiness.py`, `tests/test_market_data_router.py`, `tests/test_market_data_router_failover.py`, `tests/test_final30_market_data_router_integration.py`, and `tests/test_exit_quote.py` |
| Unauthorized API mutation and degraded-state read-only API query | `tests/test_api_control_plane_security.py` |
| Disk-space warning | `tests/test_morning_autofix.py` |
| Source bundle restoration to an external temporary checkout | Offline `git bundle verify` and temporary-clone drill recorded in the restricted Phase 2 run evidence |
| Pre-activation archive restoration to a temporary state root | Archive extraction only to a new external temporary root; no production overwrite |
| Post-activation canonical baseline restoration to a temporary state root | `tests/test_restore_canonical_active_baseline.py` plus the recorded command-line drill |
| Read-only reconciliation of restored states and no credential dependency | Restore tests and backup tests reject sensitive backup members and run without provider/network access |

## Restore command contract

```text
python scripts/restore_canonical_active_baseline.py \
  --backup-root <external-baseline-backup> \
  --destination-root <empty-external-temporary-root> --apply
```

The command must succeed when invoked from both the repository root and an
external working directory without `PYTHONPATH`. It must reject an in-repository
source or destination, altered backup members, sensitive member names, and a
non-empty destination.

## Completion evidence

The Phase 2 checkpoint records command logs, exit codes, source/data manifests,
and the specific temporary restore paths. This document deliberately contains
no raw backup contents, provider payloads, credentials, or production runtime
state.
