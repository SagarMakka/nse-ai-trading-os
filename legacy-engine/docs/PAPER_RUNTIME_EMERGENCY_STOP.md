# Supervised PAPER Runtime Emergency Stop

This procedure is for a future, explicitly authorized Phase 6 session. Phase
5 does not run any command in this document.

## Stop triggers

Request an immediate canonical stop if there is canonical/projection divergence,
monitor ownership uncertainty, activation-marker mismatch, silent JSON fallback
attempt, real-order-path approach, unresolved duplicate transition, state
corruption, or unknown economic authority.

## Canonical stop path

Use the controller's recorded emergency command, which must call the canonical
`app.runtime_lifecycle_coordinator.stop_paper_session` path. The operator must
record the returned lifecycle generation, stop result, and resulting process
identity check in the external checkpoint. Do not use a bare signal, direct
tmux kill, ad-hoc deletion, or state-file edit as a substitute.

The coordinator disables approval and releases the runtime lease. The session
loop's shutdown guard refuses a normal stop when an `OPEN` or `EXIT_PENDING`
position exists. In that condition, do not remove the last monitor owner:
maintain or hand off monitor coverage, preserve evidence, and escalate for
operator-directed protection/recovery.

## Confirmation after any stop request

1. Verify the expected runtime process identity is gone; do not kill an unknown
   PID.
2. Verify lifecycle and monitor lease state. A released monitor owner is valid
   only when no active position needs protection.
3. Run snapshot-based read-only reconciliation to an external report path.
4. Record whether orders, positions, P&L, or projections changed, with no raw
   records in Git.
5. Keep real broker execution disabled. Do not restart until a new pre-session
   gate passes and the operator supplies fresh authorization.
