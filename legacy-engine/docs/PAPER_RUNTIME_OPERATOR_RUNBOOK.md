# Supervised PAPER Runtime Operator Runbook

This runbook applies only after Phase 5 is complete and only with the exact
Phase 6 authorization. It is not a standing permission to start a runtime.

Current prepared candidate revision:

- Candidate tag: `paper-burn-in-candidate-r3`
- Preparation tag: `supervised-paper-burn-in-prepared-r3`
- Runtime-source digest:
  `bcc1a1f99baf6fc540e1635cfa4aaf341b18edc5cd27a7756b49851ba6b2f645`

## Safety invariant

- Trading mode remains PAPER.
- `allow_live_trading` and live order execution remain false.
- No direct broker order endpoint is an operator action.
- Start, stop, approval, lifecycle, and monitor ownership are governed by the
  canonical runtime coordinator; a shell, tmux command, or stale PID is never
  treated as authority.

## Before an authorized session

1. Read the current external checkpoint. Confirm Phase 5 candidate tag and
   runtime-source digest match HEAD.
2. Confirm the four exact Phase 6 authorization lines are present.
3. Run the documented read-only pre-session reconciliation command and require
   `READY_CANONICAL_ACTIVE` with an empty issue-code list.
4. Confirm canonical SQLite integrity, activation marker/generation, projection
   health, zero unexpected active positions, verified backups, free disk, and
   absence of conflicting processes and stale leases.
5. Record the intended hard deadline, canonical generation, PID/start identity
   once bound, control-state path, and emergency-stop instruction in the
   external checkpoint before a start is requested.

## Supervision rules

- The authorized controller must start only through
  `app.runtime_lifecycle_coordinator.start_paper_session`; it must not launch a
  second loop, provider helper, monitor, API, or tmux session independently.
- A lifecycle reservation prevents duplicate starts. A bound lease identifies
  the exact process, not only its PID.
- Candidate approval is session-generation-bound. No approval is forced.
- The monitor remains active and authoritative for any `OPEN` or
  `EXIT_PENDING` position. A stop that would leave such a position without a
  handoff is blocked and must be escalated to the operator.
- Never modify source, configuration, risk limits, or strategy during a
  qualifying session. Never induce a provider fault or a trade.

## After a clean, flat session

1. Confirm the controller/loop is absent and lifecycle/monitor ownership is
   released or safely handed off as applicable.
2. Run the documented post-session reconciliation command and save the raw
   report externally.
3. Verify integrity, projections, transition idempotency, P&L evidence, and
   no silent JSON fallback.
4. Generate a sanitized injected-input daily summary with
   `app.reporting.burn_in_operator_daily_summary`; append only that summary to
   the burn-in log.
5. Run the required focused lifecycle tests and full pytest, prove tests did
   not alter production `data/**`, then create the session commit and immutable
   tag only if all gates pass.

If any check fails, stop counting the session, preserve restricted evidence,
and update the external checkpoint with the smallest concrete blocker.
