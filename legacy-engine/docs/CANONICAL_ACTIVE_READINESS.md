# Canonical-Active Execution Readiness

This contract applies after PAPER execution authority has been activated in
SQLite. It is diagnostic and backup guidance; it does not start runtime or
authorize a market session.

## Diagnostic contract

`CanonicalExecutionStore.status()` is side-effect free. It creates a stable
temporary copy of the SQLite database and any WAL/SHM companions, verifies that
the source did not change during the copy, and inspects only the temporary
copy. It does not initialize a database, migrate schema, change journal mode,
checkpoint WAL, or create sidecars beside production state.

The `canonical-execution-store-status.v1` states are:

| State | Meaning |
|---|---|
| `NO_SQLITE_CONFIGURED` | No marker or database claims SQLite authority. |
| `INACTIVE_SHADOW_SQLITE` | SQLite exists only as non-authoritative diagnostic evidence. |
| `ACTIVE_CANONICAL_SQLITE` | Marker, database, schema, generation, migration manifest, projection health, PAPER-only policy, and no-fallback policy agree. |
| `CANONICAL_SQLITE_UNAVAILABLE` | Canonical authority is claimed but the database cannot be opened or is missing. |
| `CANONICAL_SQLITE_CORRUPT` | Integrity or metadata inspection failed. |
| `CANONICAL_SCHEMA_MISMATCH` | Schema evidence is incompatible. |
| `CANONICAL_GENERATION_MISMATCH` | Marker, activation metadata, or migration generation disagree. |
| `CANONICAL_ACTIVATION_MARKER_MISMATCH` | Marker and database authority/policy disagree. |
| `CANONICAL_MIGRATION_MANIFEST_MISMATCH` | Imported manifest evidence is absent or inconsistent. |
| `CANONICAL_PROJECTION_DIVERGENCE` | Compatibility projection health is not OK. |

Every canonical error state is fail-closed. It does not return authority to
JSON. Core legacy JSON writes to orders, positions, daily state, and the paper
transaction journal are rejected after activation except inside the canonical
post-commit projector.

## Read-only command

Run while runtime and writers are stopped:

```bash
venv/bin/python scripts/reconcile_execution_state_readiness.py --state-root data --report-path /secure/external/path/readiness.json
```

An active healthy store returns `READY_CANONICAL_ACTIVE`, an empty issue-code
list, SQLite authority `CANONICAL`, integrity `ok`, matching schema/generation/
manifest, projection health `OK`, and `silent_json_fallback=false`.

The normal operator status summary includes the same bounded execution-store
contract without running an integrity check. API GET routes retain their
side-effect-free cached-query boundary and do not refresh providers.

## Baseline backup

After separately proving runtime is stopped:

```bash
venv/bin/python scripts/create_canonical_active_baseline_backup.py \
  --confirm-runtime-stopped \
  --state-root data \
  --destination-parent /root/nse-trading-engine-backups
```

The backup command:

- refuses a non-ready canonical source or a repository-local destination;
- creates a new mode-0700 directory and mode-0600 files;
- uses a stable temporary source snapshot and SQLite's backup API so committed
  WAL pages are folded into the backup database;
- includes a verified Git bundle, activation marker, required compatibility
  projections/metadata, source manifest, and backup manifest;
- verifies Git bundle readability, SQLite integrity, schema/generation status,
  table counts, and unchanged source hashes;
- excludes `.env`, credentials, tokens, browser-auth state, and provider caches.

Restore is deliberately not automatic. Phase 2 validates restoration only in
a temporary checkout and state root. Production restore requires a separate
maintenance procedure and before/after reconciliation.

