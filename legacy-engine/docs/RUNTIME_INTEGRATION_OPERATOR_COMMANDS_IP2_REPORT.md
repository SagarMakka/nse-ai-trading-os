# Runtime Integration Operator Commands — IP2 Report

## Summary

IP2 adds read-only runtime integration summaries to operator-facing commands.
It does not change startup gating, trading decisions, broker execution, paper
order execution, paper exit execution, risk calculations, or Dhan auth/token
logic.

## Files

- `app/runtime_integration_render.py`
- `scripts/runtime_truth.py`
- `scripts/status_summary.py`
- `scripts/paper_watch.py`
- `tests/test_runtime_integration_operator_commands.py`

## Behavior

- `runtime_truth.py --json` includes a `runtime_integration` object.
- `status_summary.py` includes a `runtime_integration` object.
- `paper_watch.py` snapshots include `runtime_integration`.
- Paper watch human output includes `INTEGRATION_STATUS`, `PRIMARY_BLOCKER`,
  and `NEXT_SAFE_ACTION`.
- Integration collection failures return a safe `UNKNOWN` summary with
  `paper_entry_allowed=false`, `paper_runtime_allowed=false`,
  `can_start_new_session=false`, and `can_resume_existing_session=false`.

## Safety

- Read-only only.
- No file writes.
- No network calls added by IP2.
- No broker/order execution imports.
- No Dhan live calls.
- No `.env`, token, credential, or runtime data dump.
- No full NSE scan.
