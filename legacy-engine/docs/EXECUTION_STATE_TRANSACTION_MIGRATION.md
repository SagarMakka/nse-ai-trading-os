# Transactional Execution State Migration Design

Status: design only. This document does not create a database, migrate runtime JSON, or change application behavior.

## 1. Scope and review conclusion

The execution state currently spans several independently written JSON documents:

| State | Current contract and owner | Important readers |
|---|---|---|
| `orders.json` | list of paper entry/exit order records; `app.paper_broker` creates entries and `app.position_manager` closes/updates matching orders | API, reconciliation, lifecycle diagnostics, reporting, learning |
| `positions.json` | list of `PENDING_ENTRY`, `OPEN`, `EXIT_PENDING`, and terminal position records; `app.paper_broker` creates entries, `app.position_manager` evaluates and closes them | monitor, API, risk gates, EOD, lifecycle diagnostics |
| `daily_state.json` | date, trade counters, realized/gross/net P&L, charges, stop-loss locks; `app.position_manager` and EOD/reconciliation update it | risk engine, session gates, reporting, learning |
| `paper_transaction_journal.json` | one pending/committed/failed paper-entry transaction record; `app.paper_broker` writes and verifies it | entry readiness and recovery checks |
| `trade_journal.json` | append-only event list written through `app.journal.trade` | learning, API, reporting |
| `audit_log.json` | append-only sanitized audit list written through `app.journal.audit` and direct audit helpers | API, operations, recovery |

The current storage layer uses per-file locks, atomic temporary-file replacement, backups, and best-effort corruption recovery (`app.storage.read_json`, `write_json`, `append_json`). Those properties protect individual files, but an entry currently spans a journal write plus separate order and position writes, and exits can update positions, orders, daily P&L, and journals independently. A crash can therefore leave a cross-file combination that is individually valid but collectively impossible.

All current core owners are mapped above and below. If a future inspection finds a writer of execution state not represented in the owner matrix, migration must stop before dual-write is enabled.

The non-core consumers and maintenance writers also need explicit migration adapters: `app.api_server` exposes the JSON documents; `app.operational_hardening`, `app.operator_report`, `app.recovery_playbooks`, `app.learning_engine`, and `app.final30_readiness_overlay` read state for gates, reporting, recovery, or learning; `scripts/paper_session_loop.py` and `scripts/paper_operator.py` orchestrate approval/execution; `scripts/daily_start.py`, `scripts/morning_start_now.py`, and `scripts/morning_startup.py` roll or initialize session state; `scripts/paper_clear_stale.py` repairs stale paper state; `scripts/eod_paper_reconcile.py` reads and summarizes EOD state; and `scripts/market_open_supervisor.py`, `scripts/market_open_canary.py`, `scripts/monday_market_validation.py`, and related startup checks write control-plane state. These are readers or control-plane writers, not additional execution authorities. Each must be classified as a database query, a session/control transition, or a compatibility projection before cutover.

## 2. Recommendation: SQLite in WAL mode for this host

SQLite is recommended for this single-host, paper-only execution engine because it supplies one durable transaction boundary across orders, positions, intents, events, and P&L postings; requires no server process; supports foreign keys, uniqueness constraints, and recovery from a hot journal; and WAL mode permits readers such as the monitor and API to read a consistent snapshot while a writer commits. The expected workload is bounded and local: a small number of monitor/session processes, short transactions, and at most one writer at a time under a database write lock.

SQLite is not the only valid solution. PostgreSQL is preferable if the system becomes multi-host, requires independent high availability, needs many concurrent writers, or must coordinate with external services centrally. A managed relational database would also improve operational observability at the cost of a service dependency, credentials, backups, and network failure modes. DuckDB is optimized for analytical workloads rather than concurrent transactional execution. LMDB can provide durable single-host transactions but has a less conventional relational constraint/query model for this state. Continuing with JSON plus a global lock is the smallest change, but it retains cross-file atomicity, indexing, schema, and recovery problems. A durable event log plus projections is viable, but would add replay and projection machinery that SQLite can provide with less operational surface here.

Proposed database settings:

```sql
PRAGMA journal_mode = WAL;
PRAGMA synchronous = FULL;
PRAGMA foreign_keys = ON;
PRAGMA busy_timeout = 5000;
PRAGMA wal_autocheckpoint = 1000;
```

`synchronous=FULL` is intentional for execution state. A lower setting is not acceptable without an explicit durability review. WAL checkpoints must be monitored; a long-lived reader must not be allowed to prevent checkpoint progress indefinitely.

## 3. Relational schema

The following is a logical schema. Exact column types and indexes are implementation decisions for the migration, but identifiers and uniqueness rules are mandatory.

### 3.1 Sessions and candidates

`execution_sessions`

- `session_id TEXT PRIMARY KEY` — immutable UUID/ULID.
- `trading_date TEXT NOT NULL`, `timezone TEXT NOT NULL`.
- `mode TEXT NOT NULL CHECK (mode = 'PAPER')`.
- `state TEXT NOT NULL` — `CREATED`, `RUNNING`, `STOPPING`, `STOPPED`, `EOD`, `RECOVERY_REQUIRED`.
- `generation INTEGER NOT NULL` — monotonically increasing per session restart.
- `monitor_owner_id TEXT`, `monitor_lease_expires_at TEXT`.
- `created_at`, `started_at`, `stopped_at`, `updated_at TEXT NOT NULL`.
- `reason TEXT`, `metadata_json TEXT` for non-authoritative diagnostics only.

Unique index: `(trading_date, generation)`. At most one `RUNNING` session may exist for a trading date; enforcement is by a partial unique index plus an operator-controlled recovery path.

`candidates`

- `candidate_id TEXT PRIMARY KEY` — preserve the current candidate identity.
- `session_id TEXT NOT NULL REFERENCES execution_sessions`.
- `candidate_fingerprint TEXT NOT NULL` — stable normalized signal/risk identity.
- `status TEXT NOT NULL` — `CREATED`, `APPROVED`, `REJECTED`, `EXPIRED`, `EXECUTED`.
- symbol, strategy, direction, intended entry, stop, target, quantity, and candidate timestamps.
- `approval_agent`, `approval_reason`, `approved_at`, `expires_at`.
- `source_json TEXT` for the original non-secret candidate evidence.

Unique indexes: `candidate_id`; `(session_id, candidate_fingerprint)` for the intended duplicate policy; `(candidate_id, status)` is not a substitute for idempotency.

### 3.2 Entry intents and orders

`entry_intents`

- `entry_intent_id TEXT PRIMARY KEY`.
- `candidate_id TEXT NOT NULL REFERENCES candidates`.
- `idempotency_key TEXT NOT NULL UNIQUE` — deterministic key such as `ENTRY:<candidate_id>`.
- `status TEXT NOT NULL` — `REQUESTED`, `AUTHORIZED`, `COMMITTED`, `REJECTED`, `UNKNOWN`.
- authoritative risk/config evidence hash, approval evidence hash, and timestamps.
- `order_id TEXT`, set only when the order row is created.

`orders`

- `order_id TEXT PRIMARY KEY` — current stable paper order identifier.
- `entry_intent_id TEXT REFERENCES entry_intents`.
- `candidate_id TEXT REFERENCES candidates`.
- `position_id TEXT` (foreign key added after the position table is defined).
- symbol, strategy, direction/side, quantity, intended price, fill price, stop, target, mode, and fill-model version.
- `status TEXT NOT NULL` — `PENDING_ENTRY`, `FILLED`, `CANCELLED`, `REJECTED`, `CLOSED`, `UNKNOWN`.
- `external_order_id TEXT` nullable and unique when present; it remains nullable for paper execution.
- `created_at`, `filled_at`, `closed_at`, `updated_at`.
- serialized risk, safety, and execution-quality evidence.

Unique indexes: `order_id`; `entry_intent_id`; `external_order_id` where non-null. No order may be `FILLED` without a corresponding position and committed entry intent.

### 3.3 Positions, transitions, exits, and P&L

`positions`

- `position_id TEXT PRIMARY KEY` — current position identity.
- `order_id TEXT NOT NULL UNIQUE REFERENCES orders`.
- `candidate_id TEXT REFERENCES candidates`.
- symbol, strategy, direction, quantity, entry price/time, stop, target, and mode.
- `status TEXT NOT NULL` — `PENDING_ENTRY`, `OPEN`, `EXIT_PENDING`, `CLOSED`, `FORCE_CLOSED`, `CANCELLED`, `STALE_CLEARED`.
- current exit intent reference, close reason, exit fill/trigger prices/times, and `closed_at`.
- `generation INTEGER NOT NULL` for optimistic concurrency.
- `created_at`, `updated_at`.

`transition_events`

- `event_id TEXT PRIMARY KEY`.
- `aggregate_type TEXT NOT NULL` (`SESSION`, `CANDIDATE`, `ENTRY_INTENT`, `ORDER`, `POSITION`, `EXIT_INTENT`).
- `aggregate_id TEXT NOT NULL`, `sequence INTEGER NOT NULL`.
- `from_state TEXT`, `to_state TEXT NOT NULL`.
- `idempotency_key TEXT NOT NULL UNIQUE`.
- actor/owner, reason, event time, and sanitized payload.

Unique index: `(aggregate_type, aggregate_id, sequence)`. The event is written in the same transaction as the state transition.

`exit_intents`

- `exit_intent_id TEXT PRIMARY KEY`.
- `position_id TEXT NOT NULL REFERENCES positions`.
- `idempotency_key TEXT NOT NULL UNIQUE` — deterministic for a position and exit cause, for example `EXIT:<position_id>:STOP_LOSS`.
- `status TEXT NOT NULL` — `REQUESTED`, `EXIT_PENDING`, `FILLED`, `CANCELLED`, `UNKNOWN`, `RECONCILED`.
- reason, selected quote source, event/received timestamps, trigger/fill prices, requested quantity, and generation.
- `created_at`, `submitted_at`, `filled_at`, `updated_at`.

`pnl_postings`

- `posting_id TEXT PRIMARY KEY`.
- `position_id TEXT NOT NULL REFERENCES positions`.
- `exit_intent_id TEXT REFERENCES exit_intents`.
- `idempotency_key TEXT NOT NULL UNIQUE` — one posting per economic close component.
- `posting_type TEXT NOT NULL` — `GROSS_REALIZED`, `PAPER_CHARGES`, `NET_REALIZED`, or a future adjustment type.
- signed integer minor units (for example paise) rather than floating-point money.
- accounting date, currency, created time, and source event.

The authoritative daily total is the sum of postings for the accounting date. A cached daily summary may exist, but it is not the ledger.

### 3.4 Audit events

`audit_events`

- `audit_event_id TEXT PRIMARY KEY`.
- `idempotency_key TEXT NOT NULL UNIQUE` where the event is operationally retried.
- session, actor, event type, aggregate references, event time, sanitized payload, and schema version.

Audit events are not the accounting ledger and must not be used to infer order state. `trade_journal.json` and `audit_log.json` are projections during migration, not independent authorities.

## 4. Keys and invariants

Required keys are stable across retries and process restarts:

- entry: `ENTRY:<candidate_id>`;
- exit request: `EXIT:<position_id>:<normalized_exit_reason>`;
- transition: `TRANSITION:<aggregate_type>:<aggregate_id>:<sequence>`;
- P&L: `PNL:<exit_intent_id>:<posting_type>`;
- audit: caller-supplied event key or a generated UUID when the event is inherently unique.

State-machine invariants:

1. Every order, position, entry intent, exit intent, transition, and posting has a durable primary key.
2. `PAPER` is the only execution mode accepted by this migration.
3. A candidate must be approved and unexpired before an entry intent can become authorized.
4. One candidate can create at most one entry intent and one order through the unique idempotency key.
5. A filled order has exactly one position; an active position has exactly one order.
6. A symbol may have at most one active position under the current risk policy.
7. `OPEN -> EXIT_PENDING` requires one committed exit intent and one transition event in the same transaction.
8. `EXIT_PENDING` cannot be evaluated as a second ordinary exit. Retries resolve the existing intent by idempotency key.
9. `EXIT_PENDING -> CLOSED/FORCE_CLOSED` requires a filled/reconciled exit intent and exactly-once P&L postings.
10. A closed position cannot return to an active state.
11. Daily P&L is derived from postings; no exit may increment the daily counter twice.
12. Transition sequence numbers are contiguous per aggregate, except for explicitly recorded recovery transitions.
13. JSON projections never authorize a new execution and never outrank the database.
14. Safety flags (`real_broker_order_path_called`, `credentials_printed`, live-disabled state) remain fail-closed and are represented as audit/evidence fields, not mutable authorization shortcuts.

## 5. Entry and exit transaction semantics

### Entry commit

The entry transaction is one SQLite transaction:

1. Begin `IMMEDIATE` transaction.
2. Verify session generation/lease, PAPER mode, kill switch, candidate approval/expiry, risk, protection, and capacity.
3. Insert or resolve `entry_intents` by `idempotency_key`.
4. Insert the order as `FILLED` for the paper fill model and insert its position as `OPEN` (or use an explicit `PENDING_ENTRY` state if the fill model becomes asynchronous).
5. Insert the entry transition event and audit event.
6. Commit.

The durable commit point is the SQLite `COMMIT`, not a journal row written before the order/position rows. If a separate paper transaction journal is retained temporarily, it becomes a diagnostic projection of the database transaction.

### EXIT_PENDING semantics

Normal SL/target evaluation first creates an exit intent and transitions `OPEN` to `EXIT_PENDING` in one short transaction. It must include the router-selected quote identity and timestamps used for the decision. It must not close the position in a later process merely because a second monitor cycle sees the breach.

The fill transaction then:

1. Locks/resolves the exit intent by idempotency key.
2. Accepts only the current position generation and `EXIT_PENDING` state.
3. Records the paper fill, transitions the position to `CLOSED` or `FORCE_CLOSED`, and closes the order.
4. Inserts gross, charges, and net P&L postings with unique keys.
5. Inserts transition/audit events.
6. Commits.

For a future external broker, the call cannot be made atomically with SQLite. The safe sequence is durable `EXIT_PENDING` plus an outbox/submission record before the external call; after a crash, the system must reconcile by external order identity before retrying. An ambiguous external result is `UNKNOWN`, never an automatic second order.

### Monitor lease and generation

`execution_sessions` owns a renewable monitor lease: `owner_id`, `generation`, and expiry. A monitor cycle carries all three. A write transaction rejects an expired lease or stale generation. Acquiring a new lease increments generation only after the prior owner is expired/stopped and an audit event records the handoff. A heartbeat alone never authorizes an exit; it only proves ownership freshness.

The current `position_monitor.run_position_check` and `fast_monitor_health` become observers of the lease. The current half-second evaluation cadence is not changed by this design.

## 6. Crash behavior

SQLite atomicity applies to statements inside one transaction:

| Crash point | Required result after reopen |
|---|---|
| before `BEGIN` | no state change |
| after session/candidate reads, before intent insert | no state change; retry allowed |
| after entry intent insert, before order/position insert | whole transaction rolls back; retry by same key |
| after order insert, before position insert | whole transaction rolls back; no orphan order |
| after position insert, before transition/event | whole transaction rolls back; no OPEN position without event |
| after entry transition, before `COMMIT` | whole transaction rolls back |
| after `COMMIT`, before response | retry returns the committed result by idempotency key |
| after `OPEN -> EXIT_PENDING`, before response | retry resolves the existing exit intent; no duplicate exit |
| after exit fill, before P&L posting | whole fill transaction rolls back; position remains `EXIT_PENDING` |
| after P&L posting, before `COMMIT` | whole fill transaction rolls back; no partial ledger |
| after exit `COMMIT`, before projection | database is authoritative; projector catches up |
| during JSON projection | projection is retried atomically; it cannot change database state |
| process loss during an external broker call | intent remains `UNKNOWN`/`EXIT_PENDING`; reconcile externally before retry |

Recovery must run integrity checks, identify `UNKNOWN` intents, verify event sequences, and block new entries when an invariant cannot be proven.

## 7. JSON shadow projection and migration phases

### Shadow projection contract

SQLite becomes the execution authority first. A projection worker reads committed transition/event cursors and writes compatibility JSON atomically using the existing storage replacement pattern. It must write `orders.json`, `positions.json`, `daily_state.json`, `trade_journal.json`, `audit_log.json`, and the paper transaction compatibility view from one database snapshot. Each projection includes `projection_schema_version`, `source_db_revision`, and `projected_at`.

Projection rules:

- never read JSON to make an execution decision after cutover;
- never partially append a JSON journal outside the projector;
- write a temporary file, fsync, replace, and retain the previous projection backup;
- if projection fails, mark projection lag and block only the compatibility consumers that still require JSON; do not roll back committed execution state;
- readers may compare JSON with SQLite but may not repair SQLite from JSON automatically.

### Phases

0. **Inventory and freeze:** enumerate every writer/reader, agree on field mapping, stop if any core owner is unmapped, and capture a read-only baseline without editing runtime state.
1. **Schema bootstrap:** create the SQLite schema and migration metadata in a new state root or maintenance window; verify WAL, foreign keys, backups, and integrity checks.
2. **Historical import rehearsal:** import copies into an isolated database only. Preserve unknown legacy fields in `legacy_json`; do not infer economic events from ambiguous rows. Produce reconciliation reports.
3. **Shadow writes:** continue JSON authority while writing equivalent SQLite rows/events from the same application decision. A write mismatch blocks promotion and is audited.
4. **Shadow reads:** compare selected reads—open positions, active orders, daily P&L, pending exits, and lifecycle diagnostics—without changing decisions. Require zero unexplained differences for a complete trading session and EOD cycle.
5. **Database-authoritative paper mode:** all execution decisions read SQLite; JSON is a compatibility projection. Disable direct execution-state JSON writers after proving call-site removal.
6. **Projection-only legacy period:** retain JSON for external/API compatibility, with lag and checksum monitoring.
7. **Retirement:** only after consumers are migrated, archive JSON projections read-only and retain the documented export/recovery procedure.

## 8. Reconciliation and rollback

Reconciliation must compare:

- order/position cardinality and identity;
- active-state sets and symbol uniqueness;
- candidate-to-entry-intent-to-order-to-position links;
- exit intent and `EXIT_PENDING` correspondence;
- transition sequence continuity;
- gross, charges, net, and daily totals in minor units;
- trade/audit event counts and idempotency keys;
- projection revision and database revision.

Every difference is classified as `MATCH`, `JSON_PROJECTION_LAG`, `LEGACY_UNKNOWN`, `DATABASE_MISMATCH`, or `SAFETY_BLOCK`. `DATABASE_MISMATCH` and unresolved `LEGACY_UNKNOWN` on active state block new entries and require operator review.

Rollback is a control-plane rollback, not a blind database-to-JSON overwrite:

1. Stop new approvals and entry intents.
2. Keep the database read-only for execution and preserve WAL/backups.
3. Reconcile active intents and positions; finish or explicitly quarantine unknown exits.
4. If returning to JSON authority is approved, generate JSON from a verified SQLite snapshot and record the cutover revision. Never merge independently modified JSON back into SQLite.
5. Restore the previous application version only after its state reader understands the generated projection.
6. Resume paper execution only after a fresh session/monitor lease and invariant check.

## 9. Production migration preconditions

Before any production migration is authorized:

- PAPER mode, live order execution disabled, and kill switch/safety flags verified;
- no open `PENDING_ENTRY`, `EXIT_PENDING`, or `UNKNOWN` state unless explicitly reconciled;
- EOD reconciliation passes and no duplicate active positions exist;
- all writers/readers are mapped and direct JSON execution writers are identified for removal or interception;
- an isolated import rehearsal matches orders, positions, exits, P&L, and journals;
- a tested restore of the SQLite backup and WAL exists;
- disk space supports the database, WAL, backups, and projections;
- one canonical session owner and monitor lease are established;
- operator sign-off exists for money rounding, time zone/trading-date rules, legacy unknown fields, and retention;
- no migration occurs during an active market session or while a paper exit is unresolved.

## 10. Performance, retention, and versioning

Transactions should contain only the state changes for one intent or one close; do not hold a SQLite write transaction across quote acquisition, provider calls, or external I/O. Use indexes on status, trading date, symbol, candidate ID, order ID, position ID, idempotency key, and event cursor. WAL size, checkpoint duration, busy/locked retries, transaction latency, projection lag, and database integrity-check results must be observable.

Retain execution facts and transition/audit events for the regulatory/operational retention period selected by the owner; do not delete active or unresolved state. Archive terminal events by trading date only after projections, backups, and reconciliation are complete. Keep P&L postings permanently or in an immutable accounting archive. JSON projections may have a shorter compatibility retention once no consumer depends on historical files.

Schema migrations use a `schema_migrations(version INTEGER PRIMARY KEY, applied_at, checksum, description)` table. Each migration is forward-only, transactional where SQLite permits, and accompanied by a rollback/recovery procedure. Application code checks the supported schema range at startup and fails closed on an unknown future version. Event payloads carry their own `event_schema_version`; old events are never rewritten.

## 11. Tests and fault injection

Required test groups:

- schema creation, foreign keys, uniqueness, WAL, backups, and schema-version refusal;
- entry idempotency under duplicate candidate approval and concurrent callers;
- order/position atomicity and no orphan rows;
- all allowed state transitions and rejection of illegal transitions;
- `OPEN -> EXIT_PENDING` idempotency, monitor lease expiry, generation fencing, and duplicate exit suppression;
- exactly-once gross/charge/net P&L postings and daily aggregation;
- projection ordering, lag, restart, and JSON compatibility shape;
- reconciliation against isolated legacy fixtures, including unknown and malformed fields;
- recovery from corrupt/partial legacy JSON without modifying production data;
- EOD close, session stop/start, approval expiry, and recovery-playbook behavior;
- paper safety flags and proof that no live broker path can be reached.

Fault injection must terminate the process or raise an injected error after every SQL statement and before/after each `COMMIT`, after WAL checkpoint boundaries, during projection temp-write/replace, and during lease renewal. Reopen the database after each fault and assert the invariants and idempotency outcomes above. Inject delayed/crashed monitor owners and duplicate session starts. For any future external broker adapter, inject response loss after submit and verify `UNKNOWN` reconciliation rather than a duplicate submission.

## 12. Unresolved decisions

The following decisions require owner approval before implementation, but none leaves a core state owner unmapped:

1. Whether a future real broker integration is in scope; this design assumes paper execution and treats external submission as an explicitly non-atomic extension.
2. The canonical trading-date boundary and timezone for sessions and P&L postings; current code uses NSE/IST in several paths and must be made one database rule.
3. Integer money scale and rounding policy for charges and P&L postings.
4. Whether legacy unknown JSON fields are retained indefinitely in `legacy_json` or normalized into versioned extension tables.
5. The required retention period and backup destination for immutable transition/audit/P&L history.
6. Whether API/reporting consumers may continue to read JSON indefinitely or must be migrated to a read-only query layer.
7. The exact single-writer/lease ownership policy if more than one host or container is introduced; SQLite remains recommended only for the current single-host model.

Until these decisions are approved and the import/reconciliation rehearsal passes, no runtime data migration or execution-code cutover should occur.

## Source validation map

The design was checked against the current source contracts in:

- `app/storage.py`: state roots, file locks, atomic JSON writes, backups, read-only mode, and critical-state health;
- `app/paper_broker.py`: candidate identity, entry lock, transaction journal, entry commit verification, and paper safety boundary;
- `app/position_manager.py`: ordinary exits, `EXIT_PENDING` suppression, order/position closure, daily P&L, journals, EOD force close, and lifecycle health;
- `app/position_monitor.py`: monitor loop, router protection evaluation, heartbeat, and monitor status;
- `app/position_lifecycle.py`: active/terminal states and lifecycle diagnostics;
- `app/agent_bridge.py` and `scripts/paper_session_loop.py`: candidate creation, approval, idempotent execution, and session-cycle orchestration;
- `app/journal.py`: sanitized append-only trade and audit projections;
- `scripts/eod_paper_reconcile.py` and `scripts/paper_execution_lifecycle_check.py`: EOD reconciliation and execution lifecycle checks;
- `app/api_server.py`, `app/operator_report.py`, and learning/recovery modules: compatibility readers and operational consumers.
- `scripts/daily_start.py`, `scripts/morning_start_now.py`, `scripts/morning_startup.py`, `scripts/paper_clear_stale.py`, `scripts/market_open_supervisor.py`, `scripts/market_open_canary.py`, `scripts/monday_market_validation.py`, and `scripts/eod_paper_reconcile.py`: session rollover, startup/control-state writes, stale repair, and EOD reads/writes that require explicit adapter classification.
