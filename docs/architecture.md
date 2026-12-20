# NSE Engine V2 architecture

NSE Engine V2 is a single-process, single-supervisor application with one
SQLite database and one runtime authority. The production provider is the
read-only Dhan market-data adapter; the deterministic fake provider is retained
for tests and fault injection. The system has no real broker order capability.

## Ownership and commands

The `nse` console script provides `start`, `status`, `stop`, `halt`, `resume`,
`auth`, and bounded offline `ml status|train|evaluate` maintenance commands.
The installed systemd unit owns the production process and runs the supervisor
in the foreground. The supervisor holds the canonical OS flock, uses a local
Unix control socket, and remains the only application process.

The database, lock, socket, and logs live under the configured state directory.
SQLite is the canonical durable authority; the lock and socket are ephemeral
OS coordination mechanisms. Status is derived from live process/provider state
and durable ledger state, not from log text or a persisted PID.

## Market data and authentication

The Dhan adapter validates or reuses the cached Dhan access token, connects its
WebSocket feed, subscribes to the configured NSE instruments, and exposes fresh
quotes, candles, and provider health. Credentials and the token cache remain
outside the repository. The adapter deliberately exposes no order or execution
methods.

## Paper execution and protection

Paper proposals pass deterministic instrument, quote-freshness, session, risk,
capital, position, quantity, and stop/target checks. A paper entry and its
protective plan are committed atomically in SQLite. `PaperLedger` derives open
positions and accounting from durable orders and fills, and its reconciliation
checks reject orphaned, duplicated, unprotected, or quantity-mismatched
economics.

On restart, SQLite recovery reconstructs open paper exposure before normal
entry readiness. Entries remain blocked while provider freshness or protection
is unavailable. Fresh Dhan quotes drive protection and restore HEALTHY status
before new exposure is admitted. A paper exit is local ledger accounting only;
no real broker order is placed.

## Local quant intelligence boundary

On each newly completed 5-minute candle, the supervisor builds a bounded,
point-in-time snapshot from eligible NSE instruments, fresh Dhan quotes, and
completed candles. The standard-library local quant provider loads one
immutable, hashed offline model artifact and returns either `NO_TRADE` or a
strict structured intent. The validator rejects unknown symbols, malformed
values, stale evidence, invalid price geometry, and duplicate or excessive
proposals. The model never receives database, ledger, broker, shell, or
systemd authority and never supplies quantity. It is a learned numerical
baseline, not a fixed EMA/RSI/breakout strategy.

The default mode is `SHADOW`: real market snapshots and local inference may be
audited without creating proposals. `PAPER_AUTO` is an explicit mode, but the
artifact must also carry explicit approval and still pass every existing
deterministic sizing, CP3 risk, and protection check. Provider failure, stale
data, or a `NO_TRADE` decision blocks new AI entries without affecting
market-data operation or protection of existing paper positions. Offline model
training and evaluation stay outside the real-time supervisor and do not write
economic state.

## Lifecycle and recovery

Lifecycle states are `BOOTING`, `RECOVERING`, `WAITING`, `RUNNING`, `DEGRADED`,
`NEEDS_AUTH`, `CLOSING`, and `STOPPED`. Provider failures use bounded restart
backoff. Dhan disconnects, authentication failures, stale data, protection
degradation, and internal task failures are reflected in status and recovery
state. systemd restarts the application after an unexpected process exit.

## Database and migrations

SQLite uses WAL, foreign keys, explicit transactions, and bounded operational
retention. Schema migrations and checksums are stored in the database. The
current schema is version 4 and retains compatibility with the supported v1,
v2, and v3 migration paths. Position, order, fill, protective-plan, accounting,
and bounded intelligence audit facts are durable SQLite records. Intelligence
records are diagnostic input/decision history; economic truth remains the CP3
ledger.

## Scope

The accepted system supports real Dhan market data, bounded autonomous market
intelligence, and deterministic local paper economics only. It does not embed
a fixed trading strategy or contain a real broker order path. The legacy
repository is neither imported nor migrated.
Tests use real subprocesses, local IPC, SQLite, provider faults, and crash
recovery rather than replacing the production ledger with mocks.
