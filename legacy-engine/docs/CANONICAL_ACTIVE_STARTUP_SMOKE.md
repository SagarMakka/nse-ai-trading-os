# Controlled Canonical-Active Startup Smoke

`scripts/canonical_active_startup_smoke.py` is the only Phase 3 smoke command.
It is a short, synchronous lifecycle proof, not a PAPER market-session
launcher. It never imports providers, strategies, candidate approval, broker,
or order modules.

The command requires an external report destination and must be run only after
the current-invocation authorization `OPERATOR_AUTHORIZATION:
RUN_CANONICAL_ACTIVE_STARTUP_SMOKE` has been recorded by the operator.

```bash
timeout 60 venv/bin/python scripts/canonical_active_startup_smoke.py \
  --report-path /root/nse-trading-engine-backups/stabilization-orchestrator/runs/<RUN_ID>/phase3-smoke-reconciliation.json
```

Expected intentional production-state changes are limited to
`paper_runtime_lifecycle_lease.json`, `war_room_paper_auto_approval.json`,
`position_monitor_owner.json`, and the `MONITOR_LEASE_ACQUIRED` record in
`paper_position_transition_events.json`, together with their normal
storage-managed backups, locks, and health metadata. The final lease states
must be `STOPPED`, `RELEASED`, and disabled approval respectively. Orders,
positions, daily P&L, trade journal, and transaction journal are hashed before
and after; any difference fails the smoke. The command verifies
active canonical SQLite (including integrity, activation metadata, and
projection health), binds the lease to its exact process identity, acquires and
releases an empty monitor lease, and runs post-stop read-only reconciliation.

Emergency stop is unnecessary for this synchronous bounded command; if the
outer timeout fires, do not retry automatically. Inspect the lifecycle and
monitor leases, reconcile read-only, and preserve the external report first.
