# NSE PAPER Pre-Burn-In Red-Team Audit

Audit run: `20260712T100300Z-27b0534`
Audit kind: initial read-only audit with sequential repair dispositions
Verdict: **REPAIR_REQUIRED_BEFORE_PHASE6**

## 2026-07-21 current closure update

The verdict above records the initial audit and is retained as historical
evidence. All original P0/P1/P2 findings have since been resolved and released
through the one-start repair blocks. The final engineering closeout added
strict exchange-event provenance, completed-candle enforcement, provider-wide
incident accounting, shared-provider budget fencing, typed normal-exit
evidence, atomic one-use burn-in permits, serialized lifecycle admission, and
stable canonical SQLite sidecar snapshots.

The final serial release suite passed with `7411 passed, 167 warnings` in
2135.70 seconds. Fresh reconciliation returned `READY_CANONICAL_ACTIVE` with no
issue codes, zero orders, zero OPEN positions, and zero EXIT_PENDING positions.
Runtime-source digest:
`ef0181504b317662ded33845e820e57fc042e984f616cec43e5c44479ac891cd`.
This is engineering evidence only: no real-market supervised session is
counted, candidate r5 remains invalid, and Phase 6 has not started.

## Executive conclusion

The current source is not qualified for Phase 6. The audit confirmed 21 P1 and
9 P2 defects. TEST-001 through TEST-003 and EXEC-001 through EXEC-006 are resolved,
leaving 13 P1 and 8 P2 findings unresolved. No P0 defect and no reachable
real-broker order path were found.
The engine is currently flat and fail-closed, but the frozen candidate cannot
perform or safely supervise the canonical PAPER lifecycle it claims to have
qualified.

The original canonical mutation-routing contradiction was independently
reproduced and is now resolved by EXEC-001 through EXEC-003. EXEC-004 adds one
typed canonical operation identity that replays only exact duplicates and
rejects conflicting key reuse transactionally. EXEC-005 now preserves complete,
verified closed economic history during one-shot canonical migration and permits
active-authority replay only when the migration binding is an exact no-op match.
EXEC-006 now rejects incomplete canonical close commits, validates typed exit
fill evidence and recomputed P&L inside the canonical transaction, preserves
EXIT_PENDING recoverability after rejection, and makes schema bootstrap
restartable without weakening JSON projection authority.

Phase 6 was not started. Phase 5 remains audit-invalidated. TEST-002 changed
test infrastructure plus the narrowly proven API-executor lifecycle and
status-summary call-time state-root resolution. TEST-003 changed only offline
fixture determinism and owned WebSocket bridge-reset lifecycle. Neither repair
started any runtime, provider, API server, monitor, session, tmux, auto-approval,
or trading process.

## Verified starting baseline

- Working directory and Git root: `/root/nse-trading-engine`.
- HEAD: `27b053460bbeacf2209d230e38aebd222b81e2ab`.
- Tags at HEAD: `paper-burn-in-candidate-v1` and
  `supervised-paper-burn-in-prepared-v1`.
- Frozen manifest independently recomputed to
  `9351fd04e6d5c347cc93a0c4c3f6827cfc1a15be7962173f3bc5f67eb6d249c1`
  over 424 files, with zero file-hash mismatches.
- Pre-existing tracked dirt was confined to protected `data/**`; pre-existing
  untracked artifacts were the canonical SQLite file, one data backup, and
  `docs/PERMANENT_BROWSER_ACCESS.md`.
- No unexpected tracked source change was present.
- Host process inspection found no NSE runtime, provider, API, monitor,
  supervisor, auto-approval, pytest, migration, compaction, or prior validation
  writer. Unrelated platform/editor/Codex processes were ignored.
- `.env`, credential values, tokens, auth headers, browser-auth state, and raw
  production records were not inspected.

## Fresh canonical-state evidence

The snapshot-based read-only reconciliation returned:

- `READY_CANONICAL_ACTIVE` and `ACTIVE_CANONICAL_SQLITE`;
- SQLite integrity `ok`, schema version 1;
- generation `f17a76ff32da07ca5bd628e0`;
- activation manifest `MIGRATION:67829f5decef21ce2c52e9a0`;
- projection health `OK`, legacy core writes blocked, no JSON fallback;
- zero orders, zero OPEN positions, zero EXIT_PENDING positions;
- zero issue codes and matching storage, order/position, P&L, audit,
  timestamp, residue, and transition-idempotency checks.

This proves the current empty production state is internally consistent. It
does not prove that a runtime mutation can enter and leave that state safely.

## Independent specialists

Ten isolated read-only reviews were completed:

1. canonical execution state;
2. position, exit, and monitor safety;
3. market data and ExitQuote;
4. PAPER entry, risk, and Final30;
5. runtime lifecycle;
6. API and local control-plane security;
7. test isolation and determinism;
8. backup, recovery, history, and release;
9. burn-in readiness and operator control;
10. cross-cutting state-machine review.

Auditors did not edit files or communicate conclusions to one another before
reporting. The root orchestrator independently checked call paths and ran two
external-temporary, no-network reproduction probes.

## Finding summary

| ID | Severity | Evidence | Title |
| --- | --- | --- | --- |
| EXEC-001 | P1 | CONFIRMED_REPRODUCED | RESOLVED — canonical runtime entry mutation routing |
| EXEC-002 | P1 | CONFIRMED_REPRODUCED | RESOLVED — canonical monitor-exit/EOD mutation routing |
| EXEC-003 | P1 | CONFIRMED_REPRODUCED | RESOLVED — marker-loss write fencing |
| EXEC-004 | P1 | CONFIRMED_REPRODUCED | RESOLVED — typed canonical operation identity and conflicting-key rejection |
| EXEC-005 | P1 | CONFIRMED_REPRODUCED | RESOLVED — canonical migration, bootstrap, closed-history, and accounting recovery safety |
| MD-001 | P1 | CONFIRMED_REPRODUCED | Fetch/ingest/pre-entry timestamps authorize normal exits |
| ENTRY-001 | P1 | CONFIRMED_STATIC | Approval and volatile entry invariants are not atomically bound |
| LC-001 | P1 | CONFIRMED_REPRODUCED | Production lease/start path self-invalidates and reports partial start as launched |
| LC-002 | P1 | CONFIRMED_REPRODUCED | Approval generation binding is bypassed and revocation is sticky |
| LC-003 | P1 | CONFIRMED_REPRODUCED | Stop, shutdown, and handoff can leave runtime or positions unmanaged |
| BURN-001 | P1 | CONFIRMED_STATIC | Authorization, digest, controller, and deadline are prose-only |
| API-001 | P1 | CONFIRMED_REPRODUCED | Unauthenticated GETs mutate/repair state and can trigger outbound work |
| API-002 | P1 | CONFIRMED_REPRODUCED | Emergency-halt endpoint does not trip the authoritative kill switch |
| API-003 | P1 | CONFIRMED_STATIC | Candidate approval bypasses consensus and separation of duties |
| TEST-001 | P1 | CONFIRMED_REPRODUCED | RESOLVED — pytest initialized twice, shared state, and inherited unsafe host flags |
| TEST-002 | P1 | CONFIRMED_REPRODUCED | RESOLVED — deny-by-default test process/network/state containment |
| TEST-003 | P1 | CONFIRMED_REPRODUCED | RESOLVED — deterministic offline/WebSocket global and reader lifecycle |
| BAK-001 | P1 | CONFIRMED_STATIC | Legacy restore permits escape and destructive unverified overwrite |
| BAK-002 | P1 | CONFIRMED_STATIC | Legacy checkpoint and `.bak` recovery are not generation-consistent |
| REL-001 | P1 | CONFIRMED_STATIC | Startup installs packages and release verification is not reproducible |
| EVID-001 | P1 | CONFIRMED_STATIC | Burn-in summary/report storage is not safely constrained or sanitized |
| EXEC-006 | P2 | CONFIRMED_REPRODUCED | RESOLVED — incomplete canonical close commits rejected |
| MD-002 | P2 | CONFIRMED_REPRODUCED | Duplicate incomplete/future candles count as entry-ready |
| MD-003 | P2 | CONFIRMED_STATIC | Backup-provider budget and emergency-protection contracts are incomplete |
| ENTRY-002 | P2 | CONFIRMED_STATIC | Final30 CAS/fallback and candidate normalization are inconsistent |
| API-004 | P2 | CONFIRMED_REPRODUCED | Timeout, redaction, bootstrap, and proxy hardening are incomplete |
| TEST-004 | P2 | CONFIRMED_STATIC | Test cleanup, clock/host determinism, and source-safety assertions are weak |
| BAK-003 | P2 | CONFIRMED_STATIC | Canonical backup provenance and all-member verification are incomplete |
| HIST-001 | P2 | CONFIRMED_STATIC | Compaction and “bounded” readers can lose rows or grow without bound |
| ACCOUNT-001 | P2 | CONFIRMED_STATIC | Cleanup, rollover, and P&L use incompatible state vocabularies |

No P0 was assigned. Some specialist reports called the Phase-6 controller and
stop gaps critical; the root classification is P1 because the current system
is flat, stopped, PAPER-only, and fail-closed. They remain unconditional Phase-6
blockers.

## Detailed confirmed blockers

### EXEC-001 — Canonical-active runtime has no entry/exit/EOD mutation route

- Affected: `app/paper_broker.py:1667-1687`,
  `app/position_manager.py:560-583,902-918`,
  `app/position_monitor.py:463-487`, `app/canonical_execution_store.py:562-720`,
  `scripts/paper_session_loop.py:668-705`.
- Evidence/call path: candidate approval reaches `paper_order`, monitor reaches
  `update_positions`, and EOD reaches `force_close_open_paper_positions`; all
  return the canonical direct-writer blocker. Canonical `request_exit` and
  `commit_exit` have no production callers, and there is no canonical entry
  method. `reserve_exit_pending`/`commit_exit_fill` are test-only call paths.
- State implication: `candidate → entry_intent → order → position` has no active
  transition, and an imported OPEN position has no runtime path through
  `EXIT_PENDING → CLOSED → P&L → audit → projection`.
- Severity/class: P1 HIGH, CONFIRMED_REPRODUCED. Existing tests assert the
  blocker and unit-test disconnected primitives; no active lifecycle test exists.
- Reproduction: root probe observed the blocker for entry, normal monitor, and
  EOD. Smallest correction: one canonical execution service for atomic entry,
  typed exit reservation/fill, P&L/audit, and post-commit projection.
- Risk/qualification: high compatibility risk; runtime digest changes; Phase 5
  and burn-in qualification are invalidated.

### EXEC-002 — Projection is stale/lossy while health remains OK

- Affected: `CanonicalExecutionStore.request_exit`, `commit_exit`, `project`,
  and `project_json_compatibility` at `app/canonical_execution_store.py:628-720`.
- Evidence/call path: SQL status/generation changes do not update position
  payload; close replaces rather than merges the order payload; event/audit
  envelopes are discarded; projector reads multiple snapshots and marks `OK`
  without content/revision comparison.
- State implication: canonical `EXIT_PENDING` projects as `OPEN`; close loses
  symbol/entry fields and cannot prove matching transition/audit evidence.
- Severity/class: P1, CONFIRMED_REPRODUCED. Projection tests do not cover
  request/close followed by reconciliation.
- Reproduction: SQLite reported `EXIT_PENDING` generation 1 while JSON reported
  `OPEN` generation 0; after close, symbol and entry price were absent while
  projection health remained `OK`.
- Correction/risk: update typed columns and payload atomically, project one
  revision with full envelopes, record/verify projection cursor and hashes.
  Medium-high compatibility risk; digest and qualification change.

### EXEC-003 — Marker loss and unfenced journals split economic authority

- Affected: `app/storage.py:167-215`, `app/journal.py`, canonical status and
  projector.
- Evidence/call path: canonical status recognizes DB-side activation without a
  marker, but storage's projection fence checks only the marker. `audit_log.json`
  and `trade_journal.json` are projected by SQLite but omitted from the fence.
- State implication: fail-closed marker faults permit JSON economic mutations;
  journal rows can exist only in JSON and later be erased by projection.
- Severity/class: P1, CONFIRMED_REPRODUCED. No marker-loss write-fence or
  post-activation journal-authority test exists.
- Reproduction: after marker removal, status still claimed canonical authority
  and reported legacy writes blocked, while `daily_state.json` write succeeded.
- Correction/risk: fence on DB-side claim without writable recursion and split
  operational logs from canonical execution events. Medium-high compatibility
  risk; digest changes; Phase 5 invalidated.

### EXEC-004 — Idempotency-key conflicts alias different aggregates

- Affected: `CanonicalExecutionStore.commit_entry`, `request_exit`,
  `commit_exit`, `import_snapshot`, canonical status/reconciliation, and the
  monitor/EOD exit-evidence handoff in `app/position_manager.py`.
- Root cause: raw idempotency-key matches returned success-like replay results
  before binding the key to operation type, order/position/intent identity,
  symbol, side, quantity, generation, economic payload, or accepted evidence.
  Per-table uniqueness did not provide one typed namespace across entry,
  exit-intent, and exit-fill operations.
- Reproduction: isolated temporary SQLite proved entry/request/fill aliasing
  across aggregates, economics, evidence, generations, restarts, operation
  namespaces, and concurrent conflicting submissions. A conflicting fill could
  reuse another position's result while leaving the intended position
  `EXIT_PENDING`.
- Correction: schema-v1 `metadata` now holds a global typed operation-identity
  registry. Each identity binds operation type, normalized key, aggregate IDs,
  symbol, side, quantity, generation, a lossless economic-payload fingerprint,
  and quote/evidence identity. Exact duplicates return `IDEMPOTENT_REPLAY`;
  new commits return `NEW_COMMIT`; conflicting reuse fails closed as
  `IDEMPOTENCY_CONFLICT` or `GENERATION_CONFLICT`.
- Safety: conflict classification occurs under the canonical SQLite transaction.
  It cannot modify the original operation, another aggregate, order/position
  state, P&L, canonical revision, or successful economic audit. Sanitized
  non-economic conflict evidence is durable across reopen without storing raw
  payloads. `BEGIN IMMEDIATE` gives concurrent conflicts one deterministic
  winner and one explicit rejection.
- Compatibility: no DDL or schema-version change was required. Existing
  schema-v1 metadata and indexes enforce the registry. Historical mutation rows
  without a valid binding fail readiness closed; migration/import rejects
  conflicting identity rather than guessing or rewriting economic history.
- Disposition: **RESOLVED** by `pre-burn-in-repair-exec-004-v1`. Forty-five new
  regressions and a 180-test broad canonical matrix passed, together with the
  existing canonical-store, entry, EXIT_PENDING, exit-fill/P&L,
  transition-owner, reconciliation, migration, EXEC-001/002/003, test-safety,
  and source-safety gates. Exactly one final serial suite passed at
  **7156 passed, 167 warnings** in 1996.03 seconds, exit code zero.

### EXEC-005 — Migration/activation can bypass authority and lose history

- Affected: `import_snapshot`, `activate`, `reconcile_snapshot`, activation CLI,
  migration CLI, benchmark bootstrap, projection verification, and canonical
  reconciliation.
- Root cause: migration accepted incomplete source relationships, silently
  omitted orphan records, and reconstructed closed positions without binding
  complete transition/audit/posting evidence. Realized P&L could therefore fall
  from 5.0 to 0.0. Migration identity did not bind all source hashes, record
  identities, accounting totals, schema, or generation, so an active database
  could misclassify a destructive re-import as a retry. Activation also lacked
  a final in-transaction source fence and independently verified post-import
  projection/reconciliation gate.
- Reproduction: isolated temporary databases covered closed P&L 5.0, complete
  closed order/position/posting history, missing postings, orphan orders and
  positions, duplicate identities/posting keys, contradictory transitions and
  prices, empty/closed/mixed history, fresh and active replay, changed snapshots,
  source-hash and generation conflicts, reopen, and reconciliation. The red
  tests demonstrated zeroed accounting, partial acceptance, replay
  misclassification, stale projection acceptance, and final-fence gaps.
- Correction: migration is now fresh-inactive-only except for an exact verified
  no-op replay. A strict versioned manifest binds migration ID, source hashes and
  generation, schema, canonical generation, record identities/counts, economic
  totals, and content fingerprints. Source relationships and economics are
  validated before and inside the canonical transaction; all imported history,
  including P&L postings, transitions, accepted evidence, and audit records, is
  preserved atomically. Missing, duplicate, orphan, or contradictory evidence
  fails closed and rolls back without inventing history.
- Replay/activation safety: an exact completed migration returns
  `IDEMPOTENT_MIGRATION_REPLAY`; changed or incomplete bindings return precise
  source, manifest, generation, orphan, or accounting conflicts. Active authority
  cannot be destructively re-imported or have its generation/marker overwritten.
  Activation occurs only after canonical counts/totals, fresh projection hashes,
  operation identity, and reconciliation pass, with a final source/process fence
  inside the SQLite transaction. Projection corruption may be repaired only for
  an otherwise exact replay.
- Compatibility: schema version remains 1; the existing migration-manifest and
  metadata facilities carry the stricter contract, so no DDL or production
  database migration was required. Legacy empty production history is accepted
  only as `LEGACY_EMPTY_VERIFIED`. Production generation
  `f17a76ff32da07ca5bd628e0` and activation manifest
  `MIGRATION:67829f5decef21ce2c52e9a0` remained unchanged.
- Disposition: **RESOLVED** by `pre-burn-in-repair-exec-005-v1`. Focused EXEC-005,
  canonical-store/reconciliation, source-safety, test-safety, backup/restore,
  benchmark, and broad canonical gates passed. Exactly one final serial suite
  passed at **7248 passed, 167 warnings** in 1963.15 seconds, exit code zero.

### MD-001 — Fetch/ingest/pre-entry timestamps authorize normal exits

- Affected: Dhan cache saving, `CacheMarketDataProvider`, router normalization,
  Zerodha WebSocket ingest, protection evaluation, and exit boundary validation.
- Evidence/call path: Dhan fetch time becomes generic per-symbol timestamp;
  generic timestamp becomes unambiguous event time. Zerodha local ingest time is
  explicitly unambiguous. No position-aware comparison rejects an LTP event
  before `opened_at`.
- State implication: non-exchange or pre-entry evidence can report protection
  and authorize ordinary stop/target transitions.
- Severity/class: P1, CONFIRMED_REPRODUCED. Explicit ambiguity and candle
  pre-entry tests exist, but production LTP provenance/pre-entry tests do not.
- Reproduction: both provider paths allowed normal exit; a quote older than the
  position returned `PROTECTED`.
- Correction/risk: persist provenance-separated event/receive/fetch time and
  revalidate a post-entry event at the irreversible boundary. Medium-high
  compatibility risk; digest and qualification change.

### ENTRY-001 — Approval and volatile entry invariants are not atomically bound

- Affected: broker router/boundary, Agent Bridge approval, kill switch, Final30
  mutation service, migration import.
- Evidence/call path: direct PAPER broker requires no durable approved candidate;
  Agent Bridge approval is in memory until after broker commit; kill switch and
  Final30 use different locks/generations; canonical import bypasses all entry
  gates.
- State implication: legacy mode can commit after halt/Final30 change or without
  durable approval; canonical maintenance can create OPEN state without broker
  authority.
- Severity/class: P1, CONFIRMED_STATIC. Tests positively execute direct broker
  candidates and do not bind approval/kill/Final30 epochs to one transaction.
- Reproduction: isolated concurrent mutation and direct-broker regression are
  required before repair; static proof is conclusive.
- Correction/risk: atomically consume a generation/session-bound approval nonce,
  kill epoch, Final30 generation/hash, capacity, risk, and entry intent in the
  canonical entry transaction. High risk; digest and qualification change.

### LC-001 — Lease/start path self-invalidates and reports partial start

- Affected: lifecycle coordinator, `paper_session_loop.write_state/acquire_lock`,
  and war-room session start.
- Evidence/call path: the child writes `PAPER_SESSION_READY` into a lease whose
  only active statuses are STARTING/RUNNING; the loop then calls war-room
  `session_start`, which calls the coordinator again. Missing pane PID/bind still
  returns `launched=true`; reservation is not one atomic CAS; a live lock older
  than 900 seconds is considered stale.
- State implication: a real loop loses canonical lease authority, can recursively
  start/compensate against itself, or coexist with another loop.
- Severity/class: P1, CONFIRMED_REPRODUCED. Smoke heartbeats literal RUNNING and
  misses this production path.
- Reproduction: READY heartbeat yielded `NO_ACTIVE_LEASE`; mocked missing pane
  PID returned launched with unbound STARTING lease.
- Correction/risk: separate lease state from display state, remove recursive
  launcher call, serialize reservation with lifetime lock/CAS, require child-ready
  binding before success. High compatibility risk; digest/qualification change.

### LC-002 — Approval binding is bypassed and revocation is sticky

- Affected: `_approval_binding_status`, `canonical_paper_auto_approval`, runtime
  lifecycle classification, and loop `_approval_allowed`.
- Evidence/call path: the correct lease/session/generation validator is used for
  cleanup, not authorization. Raw enabled/RUNNING/today state can authorize; once
  in-memory approval becomes true it survives persisted stop until later polling.
- State implication: stale/missing/wrong-generation approval can authorize PAPER
  execution in the matching process window.
- Severity/class: P1, CONFIRMED_REPRODUCED. Existing tests explicitly accept
  unbound current-day state.
- Reproduction: unbound state returned `can_place_paper_order=true`.
- Correction/risk: make binding mandatory at every approval read and immediately
  before entry commit; remove sticky/manual fallback in burn-in mode. Medium-high
  risk; digest and qualification change.

### LC-003 — Stop, shutdown, handoff, and monitor ownership are unsafe

- Affected: `stop_paper_session`, loop finalizer, daemon monitor, monitor heartbeat
  handling, handoff acknowledgment, and active-exposure predicates.
- Evidence/call path: failed stop releases the lease immediately and ignores wait;
  blocked shutdown still returns and kills the daemon monitor; heartbeat failure
  can still report READY; EXIT_PENDING is excluded by monitor/EOD predicates;
  handoff acknowledgment proves no successor identity/coverage.
- State implication: old runtime may continue unleased, or OPEN/EXIT_PENDING can
  lose its last owner and be falsely reported flat/protected.
- Severity/class: P1, CONFIRMED_REPRODUCED. Helper predicates are tested, but
  process persistence/handoff integration is not.
- Reproduction: failed stop stored STOPPED with zero wait; specialist probes
  reproduced ready status with stale ownership and loop return with active state.
- Correction/risk: generation-bound STOPPING, exact-process wait, strict exposure
  loader, non-daemon successor handoff, fail cycle on ownership loss. High risk;
  digest and qualification change.

### BURN-001 — Authorization, digest, controller, and deadline are prose-only

- Affected: burn-in plan/runbook, lifecycle start API, tmux launcher, loop parser,
  runtime manifest scope.
- Evidence/call path: start accepts no one-use authorization, digest, session date,
  controller identity, checkpoint, or deadline. Default detached command has no
  finite cycle count. The actual PATH wrapper and top-level launchers are outside
  the 424-file digest and have different hashes.
- State implication: a session can start on unqualified control-plane bytes,
  outlive the caller/disconnect, and continue without controller/deadline proof.
- Severity/class: P1, CONFIRMED_STATIC. No authorization replay, digest mismatch,
  controller-death, or hard-deadline test exists.
- Reproduction: manifest excludes `nse-paper-session`; installed, root, and scripts
  wrapper hashes differ.
- Correction/risk: explicit burn-in-only controller with one-use typed permit,
  full runtime/control digest, deadline, exact identity/watchdog, and atomic pre-gate.
  High risk; new digest and full requalification required.

### API-001 — Unauthenticated GETs mutate/repair state and trigger work

- Affected: API middleware/GET handlers, `storage.read_json`, candidate listing,
  war-room board/registry, universe, and Paperclip registry fetch.
- Evidence/call path: GET has no scope/origin check; `read_json` calls `ensure` and
  can restore backups; candidate/status GET expires and saves rows; board GET
  rewrites timestamps/candidate identity; preflight/status may perform credentialed
  outbound Paperclip calls.
- State implication: observation can repair/rollback critical state, race approval,
  launder stale board evidence, and amplify external requests.
- Severity/class: P1, CONFIRMED_REPRODUCED. Purity tests cover only selected GETs.
- Reproduction: `/positions` handler created 45 fixture files beyond the isolation
  marker.
- Correction/risk: passive no-repair readers, pure projections, explicit
  authenticated refresh/expiry transitions, cached outbound data. High compatibility
  risk; digest and API qualification change.

### API-002 — Emergency halt does not trip the kill switch

- Affected: `/paperclip/war-room/emergency-halt`, `war_room_os.emergency_halt`,
  strict broker kill-switch gate.
- Evidence/call path: endpoint only closes war-room session state; it does not halt
  kill switch, revoke generation-bound approval, stop coordinator, or hand off.
- State implication: endpoint reports success while entry kill status remains ready.
- Severity/class: P1, CONFIRMED_REPRODUCED. Tests assert only the war-room flag.
- Reproduction: after emergency halt, `strict_entry_status` remained
  `KILL_SWITCH_READY` with `ok=true`.
- Correction/risk: route through authoritative halt/coordinator or remove/rename
  endpoint. Medium risk; digest and qualification change.

### API-003 — Candidate approval bypasses governance authority

- Affected: auth identity model, decision body, Agent Bridge approval, war-room
  consensus/final-decision paths.
- Evidence/call path: one global token has no subject; client supplies approver
  name; creator is not bound; direct approval and loop do not enforce vetoes,
  required agents, consensus freshness, or creator/approver separation.
- State implication: valid order scope can approve despite missing/stale/vetoed
  governance evidence.
- Severity/class: P1, CONFIRMED_STATIC. Governance and broker tests are separate;
  no veto-to-approval integration exists.
- Reproduction: isolated candidate plus veto with mocked risk/broker should prove
  reachability before repair; static call path is conclusive.
- Correction/risk: subject-bound credentials, immutable creator, distinct approver,
  candidate/session/hash-bound consensus under entry lock. High risk; digest and
  qualification change.

### TEST-001 — Pytest initializes twice, shares state, and inherits unsafe flags

- Affected: `tests/conftest.py`, `tests/test_pytest_hang_guard.py`.
- Evidence/call path: pytest loads top-level `conftest`; collection imports
  `tests.conftest`, rerunning root creation, hooks, Popen wrapping, and environment
  assignment. All tests then share one session state root. Credential/live/provider
  environment is not scrubbed.
- State implication: double wrappers/leaked roots, order-dependent state, and
  host-dependent safety configuration invalidate full-suite equivalence.
- Severity/class: P1, CONFIRMED_REPRODUCED. A synthetic-environment probe observed
  distinct `conftest` module objects and bootstrap roots, nested Popen wrappers, one
  shared state root across three tests, and six unsafe environment names surviving
  collection. It used no provider, network, runtime, or production state.
- Correction: the hang-guard test now references the registered `conftest` module;
  managed runtime variables are scrubbed before collection and restored on exit;
  every test receives a marked external case root with teardown; collection-time
  test state paths are rerouted per case; two test-only store constants are dynamic.
- Disposition: **RESOLVED** by the TEST-001 milestone. Regression-first evidence was
  3 expected failures and 1 pass before correction, then 4 passes afterward. The
  independent after-probe found one conftest, no nested Popen wrapper, no unsafe
  synthetic variables, and 6 unique roots for 6 tests. Runtime digest did not change.

### TEST-002 — Test containment is not deny-by-default

- Affected: pytest filesystem guard, Popen wrapper, child bootstrap, hang guard.
- Evidence/call path: Python path writes are blocked, but inherited production FDs,
  non-Python child writes, direct SQLite C writes, sockets/providers, and arbitrary
  commands are not. Digest detects normal-finish damage only; hard exit bypasses it.
- State implication: known launcher-log incident can recur; a missing local mock can
  start a process/network/provider action or modify protected state before detection.
- Severity/class: P1, CONFIRMED_REPRODUCED. Isolated failing-first tests proved
  unapproved process, socket/provider transport, canonical SQLite, inherited-FD,
  production-log, surviving child/thread, and allowlist boundaries without using
  production state or a real network/provider.
- Correction: pytest now installs an irreversible audit boundary before collection
  and in child Python interpreters; network/provider access and unapproved process
  launch are default-denied; allowed child profiles receive isolated state and
  closed descriptors; protected SQLite/log/data paths are rejected; child and
  thread survivors fail teardown. Direct application-route tests receive explicit
  application-resource cleanup before containment inspection.
- Full-suite attribution exposed two API-owned executor leaks. The API executor is
  now lazy, tracks every future and retired pool, resets idempotently, and is owned
  by FastAPI shutdown. A timed-out running future remains tracked until deterministic
  cleanup. Shutdown does not affect unrelated executors.
- Status-summary attribution proved the missing `mode` was a denied legitimate fork
  converted into explicit fallback JSON. The NSE67 case now has the narrow
  `multiprocessing` profile, and status paths resolve the active state root at call
  time. The `mode == PAPER` contract and provider prohibition remain intact.
- Pytest cache remains enabled but is routed before configuration to a unique private
  `/tmp/nse-pytest-cache/run-*/cache`. Only node IDs and last-failure IDs may seed
  `--lf`/`--ff`; arbitrary cache entries are not copied, and the latest 20 runs are
  retained. Repository `.pytest_cache` is not written or made writable.
- Disposition: **RESOLVED** by `pre-burn-in-repair-test-002-v1`. Focused gates,
  926 broad affected tests, compile/diff checks, and exactly one full serial suite
  passed at **7104 passed, 167 warnings**, exit code zero. TEST-004 remains open.

### TEST-003 — Offline and WebSocket tests leak globals and threads

- Affected: offline acceptance fixture globals, strategy dedup cache, WebSocket
  `sys.modules` mock, bridge reset, daemon reader tests.
- Reproduced call path: normal and exceptional offline fixture teardown lost both
  master-path globals and prior same-candle cache contents; the WebSocket fixture
  retained its fake `sys.modules` entry; bridge reset replaced a live owned reader
  without stopping it; repeated offline fixture generation bound multiple wall-clock
  reads.
- State implication: later tests read deleted fixture paths, contaminated caches,
  fake dependencies, or overlapping daemon threads.
- Correction: exact prior path/cache/module identities are restored in `finally`;
  offline fixtures accept one normalized UTC clock and restore the temporarily bound
  canonical fixture clocks; bridge reset stops, closes, joins, and fails closed on a
  surviving owned reader without affecting unrelated threads. Reader tests now use
  deterministic events and joins instead of polling sleeps.
- TEST-004 overlap proven here: normal/exception global and cache restoration,
  exact import-module restoration, owned-reader lifecycle, event-driven teardown,
  and one-clock offline fixture repeatability. TEST-004 remains open for independent
  timezone, locale, hash-seed, PID/host-utility determinism and remaining proxy
  source-safety assertions.
- Disposition: **RESOLVED** by `pre-burn-in-repair-test-003-v1`. Final gates passed:
  7 TEST-003 regressions, 138 TEST-001 tests, 18 TEST-002 tests, 12 relevant
  TEST-004 tests, 92 dedicated source-safety tests, 161 lifecycle tests, and 1,649
  broad isolation tests. Compile/diff checks passed. Exactly one full serial suite
  passed at **7111 passed, 167 warnings** in 1872.10 seconds, exit code zero. All
  warnings remain the existing Python multiprocessing fork-deprecation category.

### BAK-001 — Legacy restore permits escape and destructive overwrite

- Affected: `scripts/rollback_restore.py` and legacy rollback runbook.
- Evidence/call path: string-prefix containment, unfiltered `extractall`, no member
  type/link validation; stop result ignored; extraction overwrites repository/state
  without staging, hashes, authority/schema/generation, or rollback. Invalid dry-run
  can be converted to success.
- State implication: archive can escape destination or leave mixed code/DB/WAL/
  marker generations while writers remain active.
- Severity/class: P1, CONFIRMED_STATIC. No adversarial archive or confirmed restore
  fixture exists.
- Reproduction: sibling-prefix and symlink-pivot tar; mocked failed stop still reaches
  extraction.
- Correction/risk: disable in-place restore; safe staged regular-file-only extraction,
  limits, verified quiescence/manifest/reconciliation, atomic promotion. High risk;
  digest and recovery qualification change.

### BAK-002 — Legacy checkpoint and `.bak` recovery are inconsistent

- Affected: `scripts/checkpoint_backup.py`, `app/storage.read_json/write_json`, daily
  startup checkpoint path.
- Evidence/call path: raw recursive tar copies mutable DB/WAL/log/runtime files with
  weak exclusions, no source fence/manifest/verification/secure fallback; automatic
  per-file backup recovery restores the previous generation independently.
- State implication: committed WAL state can be lost or secrets included; a CLOSED
  position can be resurrected OPEN without matching order/P&L/journal generation.
- Severity/class: P1, CONFIRMED_STATIC; the current state-hardening test positively
  asserts OPEN resurrection.
- Correction/risk: replace checkpoint with allowlisted manifested SQLite backup;
  critical corruption must fail closed and recover only a verified cross-file
  generation. High risk; digest/recovery qualification change.

### REL-001 — Startup installs packages and release verification is incomplete

- Affected: dependency lock/release verifier and `scripts/morning_start_now.py`.
- Evidence/call path: lock has five direct versions without transitive hashes;
  verifier does not compare installed-file hashes to checked-in expectations or
  exact interpreter; morning startup invokes pip when imports are missing and then
  declares READY from return code.
- State implication: startup mutates qualified environment/source dependencies and
  can run unreviewed transitives while release status remains OK.
- Severity/class: P1, CONFIRMED_STATIC. No startup no-install or tamper detection test
  covers this path.
- Correction/risk: remove startup installation, hard-block missing dependencies,
  exact venv/interpreter and transitive artifact hash lock/wheel set. High deployment
  risk; digest/environment qualification change.

### EVID-001 — Burn-in evidence storage/sanitization is not constrained

- Affected: operator daily summary, reconciliation/report writers, burn-in docs.
- Evidence/call path: summary can read production state and preserve symbols/prices/
  P&L when inputs are omitted; external report path need only be outside repo and is
  opened before chmod, following symlinks and permitting overwrite.
- State implication: tracked summary can leak forbidden trade detail; raw evidence
  can escape approved root, overwrite a target, or lack tamper evidence.
- Severity/class: P1 qualification-integrity defect, CONFIRMED_STATIC. No burn-in
  allowlist/no-follow/exclusive-create test exists.
- Correction/risk: required injected inputs, strict burn-in summary allowlist, approved
  root with `O_NOFOLLOW|O_EXCL`, atomic 0600 write and hash-chained manifest. Low-medium
  compatibility risk; digest/control-plane qualification changes.

## Confirmed P2 blockers

### EXEC-006 — Canonical semantic/bootstrap/recovery gaps

- Affected/evidence: canonical request/commit accepts arbitrary evidence/results and
  defaults missing P&L to zero; schema bootstrap uses non-restartable `executescript`;
  simple reconciliation misses orphan positions; entry journal detects but cannot
  repair half-commits.
- Call/state: internal caller or crash can close without matching quote/fill proof,
  strand partial schema/entry state, or omit history.
- Class/coverage: P2, CONFIRMED_STATIC; atomicity tests omit semantic identity and
  bootstrap interruption.
- Reproduction/correction/risk: empty close result, mid-DDL fault, orphan fixture, and
  second-write fault; require typed evidence/recomputed P&L, restartable transactional
  migrations, bijection, append-only entry WAL. Medium-high risk; digest/qualification
  change.
- Disposition: **RESOLVED** by `pre-burn-in-repair-exec-006-v1`. The repair was
  scoped to incomplete canonical close commits and directly required bootstrap
  restartability. Close fill validation now rejects missing/contradictory exit
  price, evidence identity, gross/net P&L, charges, and identity payloads before
  any position/order/P&L/audit success state is committed. Invalid close attempts
  return precise non-success results, leave `EXIT_PENDING` durable and retryable,
  and create no duplicate P&L or partial economic history. Exact valid retry
  remains idempotent. The performance benchmark fixture was updated to provide
  complete typed close evidence. Source-safety allowlists were updated only for
  the exact existing EXEC-006 files. ACCOUNT-001 and BAK-002 were not closed.

### MD-002 — Duplicate incomplete/future candles count as entry-ready

- Affected: router `_normalize_candles/_finalize_candles`.
- Evidence/state: raw rows are neither deduplicated nor restricted to completed bars;
  future bar age clamps to zero. Final30 can advance with insufficient distinct history.
- Class/coverage: P2, CONFIRMED_REPRODUCED; fixtures often duplicate timestamps.
- Reproduction/correction/risk: five copies of one incomplete bar were fresh and
  entry-ready; count distinct completed current-session bars and reject future bars.
  Medium risk; digest/qualification change.

### MD-003 — Provider budgets and emergency-protection contract are incomplete

- Affected: Zerodha REST provider creation/cooldown, monitor fast path, emergency
  ExitQuote/reporting.
- Evidence/state: every fast cycle can create a new provider and REST call; no shared
  budget/backoff and provider-wide errors fan out. Any timestamped price is labeled
  emergency-eligible, but no execution consumer exists.
- Class/coverage: P2, CONFIRMED_STATIC with repeated-call specialist reproduction.
- Correction/risk: shared persistent budget/backoff and error fan-out stop; report
  unprotected until a bounded canonical emergency transition exists. Medium risk;
  digest/qualification change.

### ENTRY-002 — Final30 and candidate contracts are inconsistent

- Affected: Final30 mutation service/callers/truth fallback, broker/risk normalization.
- Evidence/state: production callers omit optional CAS; protected-symbol checks occur
  before commit lock; malformed cooldown fails open; broker can reconstruct missing
  canonical truth and accept partial locks; symbol/confidence normalization permits
  whitespace/case/non-finite bypasses.
- Class/coverage: P2, CONFIRMED_STATIC; CAS/protection tests are explicit and
  single-threaded, not production-call concurrency.
- Correction/risk: mandatory generation/hash/idempotency under lock, fail-closed
  cooldown, one exact Phase-6 lock policy, normalized finite candidate fields. Medium-
  high risk; digest/qualification change.

### API-004 — API timeout/redaction/bootstrap/proxy hardening is incomplete

- Affected: bounded task runner, runtime text sanitizers, token/scopes bootstrap,
  forwarded/origin parser and default route policy.
- Evidence/state: timeout returns while old thread runs and in-flight count drops;
  synthetic token marker redaction preserves the following value; malformed auth
  config is not validated; complex Forwarded parsing and future unsafe-route default
  are not fail-closed.
- Class/coverage: P2, CONFIRMED_REPRODUCED for timeout/redaction and CONFIRMED_STATIC
  for configuration/proxy.
- Reproduction/correction/risk: underlying task completed after timeout and sentinel
  remained; cooperative/killable cancellation, centralized recursive redaction,
  validated immutable security config, standards-compliant trusted-proxy parsing and
  unsafe-method default deny. Medium risk; digest/API qualification change.

### TEST-004 — Cleanup/determinism/source-safety coverage is weak

- Affected: benchmark `mkdtemp`, compileall tests, wall-clock/PID/host utility tests,
  and safety-named proxy assertions.
- Evidence/state: temp SQLite roots and source-tree caches can leak; TZ/locale/hash/PID
  and real utilities are unpinned; several tests assert strings/filenames/staged diff
  or execute `pass` instead of the claimed boundary.
- Class/coverage: P2, CONFIRMED_STATIC.
- TEST-002 partially resolved temporary state/cache/process boundaries and behavioral
  deny hooks. TEST-003 additionally proved exact offline global/cache restoration,
  exact WebSocket module restoration, owned-reader stop/join, event-driven teardown,
  and one-clock fixture repeatability.
- Remaining independent criteria: timezone and locale control, hash-seed and PID/host
  utility determinism, source-tree bytecode/cache cleanup contracts, and behavioral
  replacements for the remaining string/filename/staged-diff/pass proxy assertions.
- Correction/risk: managed temporary directories, external bytecode/cache, injected
  clocks/process/utility facts, behavioral deny hooks and before/after manifests.
  Low-medium risk; tests-only changes can preserve digest but qualification must rerun.

### BAK-003 — Canonical backup provenance is incomplete

- Affected: canonical backup/restore manifest and Git bundle handling.
- Evidence/state: HEAD-only bundle omits dirty/untracked candidate bytes and refs while
  retaining historical secrets; fixed state names follow symlinks; restore verifies
  only selected members, not every manifested artifact/source bundle.
- Class/coverage: P2, CONFIRMED_STATIC. WAL, integrity, permissions and state-member
  tamper tests are good; symlink/history/all-member/provenance tests are absent.
- Correction/risk: no-follow opens, exact clean runtime/control digest and refs,
  historical secret policy/encryption, authenticated all-member manifest verification.
  Medium-high risk; digest/recovery qualification change.

### HIST-001 — Compaction and bounded readers can lose rows or grow without bound

- Affected: history retention/compaction, learning tail readers, canonical projector.
- Evidence/state: read/archive/replace lacks one writer lock/generation; concurrent
  appends can vanish; pagination loads full JSON and JSONL tail scans from start;
  requested 5,000 rows silently caps at 500; canonical projector rewrites all history.
- Class/coverage: P2, CONFIRMED_STATIC; only small happy paths are tested.
- Correction/risk: lock/generation-fenced rotation with fsync/hash, indexed/reverse
  pagination, explicit cap semantics, separate current projection from immutable
  history and disk retention. Medium-high risk; digest/performance qualification change.

### ACCOUNT-001 — Cleanup, rollover, and P&L vocabularies conflict

- Affected: stale cleanup, risk `daily_state`, daily rollover, EOD reconcile, normal
  close and canonical projection.
- Evidence/state: cleanup fabricates CLOSED without fill/P&L/transition; mutating reads
  reset prior-day state; EOD mixes all-time closed positions; realized P&L means gross
  in one writer and net in another; trade counts come from entry or close depending on
  consumer.
- Class/coverage: P2, CONFIRMED_STATIC; no cross-midnight historical/current contract
  test exists.
- Correction/risk: explicit `STALE_CLEARED` reconciliation state, pure reads, one
  date-bucket rollover, `closed_today`, and explicit gross/net/count authority. High
  reporting compatibility risk; digest/accounting qualification change.

## Confirmed non-blockers and verified clean areas

- Real broker execution remains hard-disabled at the lowest layer; the shared router
  does not invoke a live implementation.
- Current production state is flat, canonical-active, integrity-clean, and reconciled.
- With an intact active marker, core order/position/daily/transaction JSON writes are
  blocked outside the projector; silent JSON fallback is prohibited.
- SQLite uses WAL, `synchronous=FULL`, foreign keys, `BEGIN IMMEDIATE`, rollback, CAS,
  and unique keys; exact duplicate and ordinary concurrent exit tests are sound.
- Provider disagreement, missing timestamps, previous trading date, >30-second future
  timestamps, and stale quotes fail closed when provenance is correctly represented.
- All current POST routes are in the scope table; direct non-loopback, absent/invalid
  bearer, unrelated scope, and ordinary disallowed browser origins are rejected.
- Canonical backup uses a stable SQLite snapshot/backup API and verifies integrity,
  source stability, table counts, and restrictive permissions.
- Canonical temporary restore is external, empty-destination-only, hash-checked for
  copied state, and validates canonical authority; it has no production overwrite mode.
- Direct Python test writes to repository `data/`, `logs/`, `reports/`, and reads of
  production `.env` are blocked.
- Dhan cooldown handling and quote-only no-candle-fetch behavior are present.

## Likely defects requiring reproduction

One low-severity item remains LIKELY rather than confirmed: malformed/missing market
time can make the EOD no-new-entry cutoff inactive. Normal exchange-calendar output
mitigates it. Reproduce with isolated malformed calendar evidence before changing it.

## Speculation

None is promoted as a finding. Future live-broker behavior and future unregistered API
routes were excluded from confirmed current defects.

## Audit tests and protected-artifact evidence

- In-memory syntax compile: 374 Python files, zero failures.
- Focused audit matrix: **352 passed, 15 warnings**, exit code zero, 159.45 seconds.
- Scope included source safety, isolation, canonical execution/reconciliation,
  transition owner/monitor, ExitQuote/providers, Final30, lifecycle/session, API,
  backup/restore, benchmark cleanup, startup-smoke fixtures, history/release, wrappers,
  and war-room behavior.
- The initial read-only invocation did not run full pytest. TEST-001 requalification
  subsequently passed: 719-file in-memory compile, 199 directly related tests,
  928 broad-isolation tests with 6,144 deselected, and full pytest at **7072 passed,
  152 warnings**, exit code zero.
- The non-sensitive production-data aggregate and production-log metadata digest were
  identical before and after probes/tests.
- Runtime digest remained the frozen 424-file value.
- TEST-002 requalification subsequently passed its 18-test containment gate,
  138-test TEST-001 isolation gate, 6 relevant TEST-004 assertions, 108 source-safety
  tests, 926 broad affected tests, compile/diff checks, and exactly one full serial
  suite at **7104 passed, 167 warnings** in 1763.34 seconds. The production data
  (543 files) and logs (9 files) remained byte-identical. The current 424-file
  runtime-source digest is
  `8ecd709ef5953bb33b81ebd22d9d2cb64b8af94c07c45578fc5239477a7e68d3`.
- TEST-003 requalification subsequently passed 7 new lifecycle regressions,
  138 TEST-001 tests, 18 TEST-002 tests, 12 remaining TEST-004 lifecycle assertions,
  92 source-safety tests, 161 affected lifecycle tests, and a 1,649-test broad
  isolation matrix. Compile/diff checks and exactly one full serial suite passed at
  **7111 passed, 167 warnings** in 1872.10 seconds. Production data (543 files) and
  logs (9 files) remained byte-identical. The current 424-file runtime-source digest
  is `ba23864e7a4fbb82627e42dae6d72e741283bc73ec6e2e69a44bc653681b9226`.
- EXEC-004 requalification subsequently passed 45 new operation-identity
  regressions and a 180-test broad canonical matrix with 2 intentionally
  excluded unrelated order-dependent containment nodes. Existing canonical
  store, entry, EXIT_PENDING, exit-fill/P&L, transition-owner, reconciliation,
  migration, EXEC-001/002/003, TEST-001/002/003, and source-safety gates also
  passed. Compile/diff checks and exactly one full serial suite passed at
  **7156 passed, 167 warnings** in 1996.03 seconds. Production data (543 files;
  aggregate `78bc51c3667a7fe43ce6ebdbb42e357836455d18cc2a1baa93eaa3c60839ff43`)
  and logs (9 files; aggregate
  `e4a4a160f61d01545c3f98b48c0915256135921dd1f20ab5ae83f1b305e5f426`)
  remained byte-identical. The current 424-file runtime-source digest is
  `9d0c51adf17b28f27e04a76d12d7ab43346accfa1808c30ef9811ebe05a2358b`.
- EXEC-005 requalification subsequently passed 93 focused migration/accounting
  regressions, 63 canonical-store/reconciliation tests, 57 source-safety tests,
  57 TEST-001/002/003 safety tests, and a 318-test broad canonical matrix with
  2 known unrelated containment nodes deselected. Backup/restore, activation
  recovery, benchmark, compile, and diff gates also passed. Exactly one full
  serial suite passed at **7248 passed, 167 warnings** in 1963.15 seconds,
  exit code zero. The warnings remain the existing Python multiprocessing
  fork-deprecation category. Production data (543 files; aggregate
  `78bc51c3667a7fe43ce6ebdbb42e357836455d18cc2a1baa93eaa3c60839ff43`)
  and logs (9 files; aggregate
  `e4a4a160f61d01545c3f98b48c0915256135921dd1f20ab5ae83f1b305e5f426`)
  were byte-identical. The current 424-file runtime-source digest is
  `c1c898dec909d0c9ccdb7e37dcd5394cfc307d5b8aa01a7e5dc32d90f1fb3bab`.
  Fresh read-only reconciliation remained `READY_CANONICAL_ACTIVE`, integrity
  `ok`, projection and operation-identity health `OK`, with no issue codes,
  unexpected orders, OPEN positions, or EXIT_PENDING positions. Production
  generation and activation marker were unchanged; no production import,
  migration, or activation occurred.
- EXEC-006 requalification subsequently passed focused close/P&L/bootstrap
  regressions, the affected canonical and benchmark matrices, source-safety
  allowlist regressions, compile and diff checks, and one operator-run full
  serial suite at **7288 passed, 167 warnings** in 2159.61 seconds, exit code
  zero. Production data (543 files; aggregate
  `a321c2017448caf73271c8427a87a6f94eecd1083336ad58ba3761b0579da4cf`)
  and logs (9 files; aggregate
  `a74d2faeea4d938027083076898e3be6b8efea676bdce52db39a2297a8e312cb`)
  remained byte-identical. The current 424-file runtime-source digest is
  `15b108f9c74244b3ab9c1c5885f15a82a3d7e3710f95df532b2d169cb23a414a`.
  Fresh read-only reconciliation remained `READY_CANONICAL_ACTIVE`, integrity
  `ok`, projection and operation-identity health `OK`, with no issue codes,
  unexpected orders, OPEN positions, or EXIT_PENDING positions. No runtime,
  provider, API, monitor, session, tmux, auto-approval, or trading process was
  started.

## Precise sequential repair program

Apply at most one milestone per subsequent invocation:

1. **Test qualification foundation:** TEST-001 through TEST-003 are resolved.
   TEST-004 remains open for its independent host/timezone/locale/hash/PID and proxy
   source-safety criteria; it was not automatically closed by TEST-003.
2. **Canonical operation identity:** EXEC-004 is resolved.
3. **Canonical migration/bootstrap/accounting:** EXEC-005 is resolved with strict
   migration/history provenance and exact active-authority replay. EXEC-006 is
   resolved for incomplete canonical close rejection and bootstrap restartability.
   These closures do not close ACCOUNT-001, BAK-002, or TEST-004. Address those
   findings independently in dependency order.
4. **Lifecycle containment:** LC-001 through LC-003, BURN-001, API-002,
   API-003, ENTRY-001, and ENTRY-002 are recorded by
   `pre-burn-in-block-lifecycle-entry-v1`. The block added burn-in-only
   permit/controller/deadline/digest enforcement, generation-bound approval and
   stop semantics, unbound-start rollback, failed-stop lease retention, API
   approval governance, active exposure admission checks, and emergency
   approval cleanup. Keep Phase 6 disabled.
5. **Market/entry evidence:** MD-001 through MD-003 are recorded by
   `pre-burn-in-block-market-data-v1`. The block bound normal entry/exit
   readiness to explicit provider event provenance, rejected fetch/receive and
   websocket-ingest timestamps, required distinct completed current-session
   candles, rejected pre-entry LTP for open-position protection, kept emergency
   evidence fail-closed, and bounded provider-wide Zerodha candle request
   budgets. ENTRY-001/002 were closed in the lifecycle/entry block.
6. **API/control plane:** fix API-001 through API-004, including pure GETs,
   authoritative emergency halt, governance identity, cancellation, redaction, and
   default-deny proxy/auth configuration.
7. **Backup/release/evidence:** fix BAK-001 through BAK-003, REL-001, HIST-001, and
   EVID-001; disable unsafe legacy restore until staged verification exists.
8. **Requalification only after all P1/P2 findings close:** canonical readiness and
   reconciliation; affected/full offline recovery drills; operator-executed startup
   smoke; performance baseline; burn-in preparation; new runtime/control digest; new
   immutable revision tags; full pytest exit zero; protected artifacts unchanged.

## Candidate and phase disposition

- EXEC-004, EXEC-005, and EXEC-006 changed digest-covered canonical execution and
  migration/runtime files. The
  current 424-file runtime-source digest is
  `15b108f9c74244b3ab9c1c5885f15a82a3d7e3710f95df532b2d169cb23a414a`;
  the prior Phase-5 frozen digest remains an immutable historical reference and is
  no longer a qualification candidate.
- All prior milestone and frozen-candidate tags remain immutable historical
  references and were not moved.
- Nevertheless, the candidate is **not valid for Phase 6** because the implementation
  behind that digest has confirmed blockers.
- Phase 5 operational qualification is therefore audit-invalidated pending repairs and
  full requalification. Phase 6 must not start.
- TEST-001 is recorded by immutable milestone tag
  `pre-burn-in-test-isolation-fix-v1`; TEST-002 is recorded by
  `pre-burn-in-repair-test-002-v1`; TEST-003 is recorded by
  `pre-burn-in-repair-test-003-v1`; EXEC-004 is recorded by
  `pre-burn-in-repair-exec-004-v1`; EXEC-005 is recorded by
  `pre-burn-in-repair-exec-005-v1`; EXEC-006 is recorded by
  `pre-burn-in-repair-exec-006-v1`; TEST-004 is recorded by
  `pre-burn-in-block-test-qualification-v1`; ACCOUNT-001 is recorded by
  `pre-burn-in-block-accounting-authority-v1`; LC-001, LC-002, LC-003,
  BURN-001, API-002, API-003, ENTRY-001, and ENTRY-002 are recorded by
  `pre-burn-in-block-lifecycle-entry-v1`; MD-001, MD-002, and MD-003 are
  recorded by `pre-burn-in-block-market-data-v1`. None is a final audit tag or
  authorization for Phase 5 re-freeze, Phase 6, or another repair finding.
