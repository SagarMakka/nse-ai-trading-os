# Supervised Canonical PAPER Burn-In Plan

Milestone prerequisite: `canonical-runtime-performance-baseline-r3`.

This plan is for supervised PAPER operation only. It is not authorization to
start a session, approve a candidate, place an order, enable a live flag, or
call a provider outside an authorized session. The operator must remain present
and able to issue the emergency-stop command for every qualifying session.

## Frozen runtime candidate

The external orchestrator checkpoint records the candidate tag, exact commit,
and runtime-source digest. The digest covers tracked `app/**`, `scripts/**`,
and runtime dependency manifests, in sorted path order with each file's
SHA-256. It excludes `docs/**`, `tests/**`, `data/**`, logs, reports, and
secrets.

Current prepared candidate revision:

- Candidate tag: `paper-burn-in-candidate-r3`
- Preparation tag: `supervised-paper-burn-in-prepared-r3`
- Runtime-source digest:
  `bcc1a1f99baf6fc540e1635cfa4aaf341b18edc5cd27a7756b49851ba6b2f645`

Qualifying sessions must use that exact digest. A change to a covered runtime
artifact invalidates the smoke/performance evidence affected by it and all
qualifying session counts; it requires a new candidate before another session
can count.

## Authorization and session boundary

One session is permitted per invocation and requires all four exact lines in
the current operator request:

```text
OPERATOR_AUTHORIZATION: RUN_SUPERVISED_PAPER_SESSION_<N>
OPERATOR_CONFIRMATION: PRESENT_AND_MONITORING
OPERATOR_EMERGENCY_STOP_READY: YES
OPERATOR_SESSION_DATE_IST: <YYYY-MM-DD>
```

The controller must persist its generation, PID/start identity, deadline,
stop instruction, and status in the external orchestrator checkpoint. It must
use `app.runtime_lifecycle_coordinator.start_paper_session`, which reserves a
generation before starting, rejects a blocking/duplicate lease, and binds the
exact process identity. The session loop's finite `--cycles` boundary is the
runtime hard-stop mechanism; a controller must record the cycle-derived
deadline before requesting a start.

The canonical lifecycle coordinator owns start/stop transitions. It stops
approval on every stop path. `session_shutdown_guard` refuses an ordinary
shutdown while an `OPEN` or `EXIT_PENDING` PAPER position exists, and the
monitor owner requires a handoff before release in that condition. A controller
must therefore never kill a monitor or bypass the coordinator to meet a
deadline.

## Pre-session gate

Before a future session, the operator must record all of the following in the
restricted raw-report directory:

1. Current HEAD, candidate tag, and frozen runtime digest match.
2. No active runtime, provider, API, monitor, session, tmux, pytest, migration,
   or unknown writer process is present.
3. No stale lifecycle, approval, or monitor lease is present.
4. The canonical SQLite integrity, activation marker, schema/generation, and
   projection health are valid.
5. The read-only pre-session reconciliation command below returns
   `READY_CANONICAL_ACTIVE` with no issue codes and zero unexpected
   `OPEN`/`EXIT_PENDING` positions.
6. PAPER-only configuration is confirmed; real broker order execution remains
   unreachable.
7. The canonical baseline backup and free disk capacity are verified.
8. The IST date is a runtime-recognized NSE market date, and the documented
   emergency stop is immediately available.

## Read-only commands

These commands are deliberately the same snapshot-based reconciliation tool;
they do not start a runtime, call a provider, access credentials, or mutate
production `data/**`. Their report paths must be outside the repository and
inside the restricted burn-in evidence directory.

```bash
env PYTHONPATH=. venv/bin/python scripts/reconcile_execution_state_readiness.py \
  --report-path /root/nse-trading-engine-backups/paper-burn-in/<session>/pre-session-reconciliation.json

env PYTHONPATH=. venv/bin/python scripts/reconcile_execution_state_readiness.py \
  --report-path /root/nse-trading-engine-backups/paper-burn-in/<session>/post-session-reconciliation.json
```

`app.reporting.burn_in_operator_daily_summary` is the burn-in sanitized
daily-summary generator. It requires injected inputs, never reads production
state, and emits only allowlisted counts, date/session, safety state, warnings,
and aggregate P&L fields. Only that sanitized result may be committed to
`SUPERVISED_PAPER_BURN_IN_LOG.md`. Raw provider payloads, trade records,
tokens, and reports remain external.

## Counting a session

A session counts only after canonical clean stop, process/lease verification,
post-session reconciliation with zero unexplained issues, projection and
idempotency checks, and a zero-failure full regression suite. The summary must
state the frozen digest and whether the session observed no trade, entry, exit,
P&L, EOD, or rollover. No setup, approval, or trade may be forced to fill an
evidence gap.

Five successful sessions on distinct NSE trading dates are the minimum count.
After ten clean no-trade sessions without a natural entry, record
`WAITING_FOR_MARKET_EVENT`; do not tune strategy or fabricate a trade.
