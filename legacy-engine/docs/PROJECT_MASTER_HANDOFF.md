# NSE PAPER Trading Engine — Master Handoff

## Current milestone

Milestone reference: `final-engineering-market-event-authority-v1`
Program: `NSE_PAPER_FINAL_AUTONOMOUS_COMPLETION` version `4.0`
Program phase: Phase 1 engineering closeout validated; deterministic offline
market-day replay and recovery qualification are next

The engine remains permanently PAPER-only. Canonical SQLite execution authority
is active; JSON execution files are compatibility projections and are not an
authority fallback.

The 2026-07-21 engineering closeout hardened exchange-event provenance,
completed-candle authority, provider-wide incident accounting, shared Zerodha
request budgets, strict normal-exit evidence, one-use burn-in permits, and
generation-bound lifecycle admission. Provider fetch time is not accepted as
exchange event time, normal exits require typed fresh `LTP` evidence with
`CONSENSUS_OK`, and malformed shared state fails closed. The canonical SQLite
sidecar snapshot path now retries a disappearing WAL/SHM file instead of
misclassifying the stable database.

Final serial validation passed with `7411 passed, 167 warnings` in 2135.70
seconds. Production data/log metadata and `.env` metadata were unchanged across
the suite; `.env` content was not read. Fresh reconciliation is
`READY_CANONICAL_ACTIVE` with SQLite integrity `ok`, projection health `OK`,
operation-identity health `OK`, no issue codes, zero orders, zero OPEN
positions, and zero EXIT_PENDING positions. The current runtime-source digest
is `ef0181504b317662ded33845e820e57fc042e984f616cec43e5c44479ac891cd`.
Candidate r5 remains historical and invalid for Phase 6; no qualifying
supervised Session 1 exists and no permit was created or consumed.

## Pre-burn-in red-team status

The repair closure audit verdict is
`CLEAN_FOR_PHASE1_TO_PHASE5_REQUALIFICATION`. The original Phase-5 candidate
and preparation tags remain immutable historical references. The r2 burn-in
candidate was prepared, but the first Session-1 start attempt exposed a
runtime-source lifecycle defect before any valid supervised PAPER session ran.
That attempt is not counted and r2 is invalidated.

One-start repair Blocks 1 through 7 are complete and tagged:

- `pre-burn-in-block-test-qualification-v1`
- `pre-burn-in-block-accounting-authority-v1`
- `pre-burn-in-block-lifecycle-entry-v1`
- `pre-burn-in-block-market-data-v1`
- `pre-burn-in-block-api-boundary-v1`
- `pre-burn-in-block-backup-authority-v1`
- `pre-burn-in-block-release-evidence-history-v1`

Resolved audit findings now include TEST-001 through TEST-004,
ACCOUNT-001, EXEC-001 through EXEC-006, LC-001 through LC-003,
BURN-001, API-001 through API-004, ENTRY-001 through ENTRY-002, and
MD-001 through MD-003, BAK-001 through BAK-003, REL-001, EVID-001, and
HIST-001.

Latest runtime-source validation: full serial pytest passed with
`7336 passed, 167 warnings` in 2925.36 seconds after the Phase 6 lifecycle
repair. Fresh reconciliation remained `READY_CANONICAL_ACTIVE`; canonical
SQLite is active with integrity `ok`, projection health `OK`, operation identity
`OK`, no issue codes, zero orders, zero OPEN positions, and zero EXIT_PENDING
positions. Production data/log metadata was unchanged across the full suite.
The current r3 runtime-source digest is
`bcc1a1f99baf6fc540e1635cfa4aaf341b18edc5cd27a7756b49851ba6b2f645`.

Earlier pre-one-start baseline context: TEST-001 through TEST-003 and EXEC-001
through EXEC-006 were already resolved before the one-start repair campaign.
Block 1 subsequently closed TEST-004. Pytest now has one bootstrap identity,
one external case root per test, PAPER-safe environment isolation, and
deny-by-default process/network/provider/SQLite/log/FD containment propagated
to child Python. Allowed subprocess profiles are explicit, and child/thread
survivors fail teardown.

TEST-002 also added explicit API-executor ownership: lazy initialization, tracked
timeout futures/retired pools, idempotent shutdown/reset, and FastAPI shutdown
cleanup. Status summary resolves the active state root at call time. Pytest cache is
enabled at a unique private `/tmp/nse-pytest-cache/run-*/cache`, retains the latest
20 runs, and copies only safe node/failure IDs for `--lf`/`--ff`.

TEST-003 restores exact offline master-path and strategy-cache contents on normal
and exceptional exits, restores exact prior WebSocket module/bridge identity, and
stops/closes/joins the owned bridge reader before replacement. Offline fixtures use
one injectable UTC clock, and affected reader tests use events and joins rather than
polling sleeps. TEST-004 is now resolved by Block 1 deterministic qualification.

EXEC-004 establishes one typed canonical operation-identity namespace for entry,
exit-intent, and exit-fill commits. A key is durably bound to aggregate identity,
generation, economic-payload fingerprint, and accepted evidence. Exact duplicates
return `IDEMPOTENT_REPLAY`; differing reuse fails closed as
`IDEMPOTENCY_CONFLICT` or `GENERATION_CONFLICT`. Conflicts cannot mutate economic
state, P&L, revision, or successful audit evidence. Concurrent claims have one
transactional winner, and reopen/reconciliation preserve and validate the binding.
Schema version remains 1; no production migration was applied.

EXEC-005 makes canonical migration a one-shot fresh-inactive transaction, except
for a cryptographically bound exact no-op replay. Its strict manifest binds source
hashes/generation, schema, canonical generation, record identities/counts,
economic totals, and content fingerprints. Complete closed order, position,
transition, accepted-evidence, audit, and P&L-posting history is preserved;
missing, orphaned, duplicate, or contradictory evidence fails closed atomically.
An active authority rejects changed snapshots, generation changes, and destructive
bootstrap, and activation occurs only after fresh projection and reconciliation
verification under a final transaction fence. Schema remains version 1 and no
production database was migrated or reactivated.

EXEC-006 rejects incomplete canonical close commits. Exit-fill payloads must
carry typed identity, exit price/fill price, accepted evidence identity,
gross/net P&L, and charges consistent with the position and order inside the
canonical SQLite transaction. Invalid close attempts cannot create order,
position, P&L, or success-audit state and leave `EXIT_PENDING` recoverable;
exact valid retry remains idempotent. Bootstrap now uses restartable ordered
transactional schema initialization. ACCOUNT-001, BAK-002, and TEST-004 remain
open.

Exactly one final serial suite passed with `7288 passed, 167 warnings` in 2159.61
seconds. The warnings remain the existing multiprocessing fork-deprecation
category. The current 424-file runtime-source digest is
`15b108f9c74244b3ab9c1c5885f15a82a3d7e3710f95df532b2d169cb23a414a`.
Production data (543 files; aggregate
`a321c2017448caf73271c8427a87a6f94eecd1083336ad58ba3761b0579da4cf`)
and logs (9 files; aggregate
`a74d2faeea4d938027083076898e3be6b8efea676bdce52db39a2297a8e312cb`)
were byte-identical. Fresh reconciliation remained `READY_CANONICAL_ACTIVE`
with integrity `ok`, projection and operation-identity health `OK`, no issue
codes or unexpected orders, and zero OPEN/EXIT_PENDING positions. Production
generation `f17a76ff32da07ca5bd628e0` and its activation marker (manifest
`MIGRATION:67829f5decef21ce2c52e9a0`) were unchanged. TEST-004 remains unresolved.

## Canonical execution baseline

- Store state: `ACTIVE_CANONICAL_SQLITE`
- Schema version: `1`
- Database generation: `f17a76ff32da07ca5bd628e0`
- Migration manifest: `MIGRATION:67829f5decef21ce2c52e9a0`
- Projection health: `OK`
- JSON authority: `PROJECTION_ONLY`
- Silent JSON fallback: prohibited
- Core legacy economic JSON writes: blocked outside the canonical projector
- Real broker execution: disabled

Phase 1 replaced the misleading `inactive_shadow_sqlite` active-store label
with an explicit typed execution-store contract. Status inspection now operates
on stable temporary copies, so it cannot initialize, checkpoint, or create
SQLite sidecars beside production state. Reconciliation reports active
canonical readiness separately from pre-activation readiness.

The persistent post-activation baseline backup is recorded in the external
orchestrator checkpoint and its own restricted manifest; raw state is not
committed to Git.

## Phase 2 completion

The offline recovery matrix is documented in
`docs/CANONICAL_EXECUTION_RECOVERY_DRILLS.md`. Fixture-backed drills cover
fail-closed canonical-state classifications, transaction rollback/retry and
idempotency, WAL-safe backup handling, lifecycle/monitor fencing, provider and
API safety fixtures, disk warnings, and restore safety.

The post-activation canonical baseline restored successfully into external
temporary roots through the CLI both from the repository and from an external
working directory. The source bundle and pre-activation state archive also
restored only into external temporary roots. Reconciliation of restored state
was read-only; production `data/**` remained byte-for-byte unchanged.

No runtime, monitor, API, provider, auto-approval, supervisor, tmux session, or
trading process was started during Phase 2. No production order, position, or
P&L mutation was authorized.

## Phase 3 completion

The operator-authorized bounded smoke completed successfully on the canonical
runtime build. It acquired a unique lifecycle generation and exact process
identity, verified active canonical SQLite and projection health, initialized
and released an empty monitor owner, and left approval/candidate/order/provider
paths blocked. The final lifecycle lease is `STOPPED`, monitor owner is
`RELEASED`, and approval is disabled.

Smoke evidence and its raw reconciliation remain only in the restricted
external orchestrator run directory. Independent post-smoke reconciliation was
`READY_CANONICAL_ACTIVE` with no issue codes, zero OPEN/EXIT_PENDING positions,
and zero orders. The full regression suite passed with `7068 passed, 152
warnings`; production economic projections remained unchanged.

## Phase 4 completion

The deterministic, external-temporary-root performance harness is documented
in `docs/CANONICAL_RUNTIME_PERFORMANCE_BASELINE.md`. It did not demonstrate a
technical pathology requiring an optimization. The harness-only status-summary
global-data-root leak was corrected and covered by a regression test. Final
Phase 4 regression evidence was `7069 passed, 152 warnings`.

## Phase 5 completion

The supervised burn-in preparation documents are:

- `docs/SUPERVISED_PAPER_BURN_IN_PLAN.md`
- `docs/SUPERVISED_PAPER_BURN_IN_LOG.md`
- `docs/PAPER_RUNTIME_OPERATOR_RUNBOOK.md`
- `docs/PAPER_RUNTIME_EMERGENCY_STOP.md`

The frozen runtime-source digest is
`9351fd04e6d5c347cc93a0c4c3f6827cfc1a15be7962173f3bc5f67eb6d249c1`.
It covers 424 tracked runtime artifacts under `app/**`, `scripts/**`, and the
runtime dependency manifests; it excludes documentation, tests, runtime data,
logs, reports, and secrets. The canonical lifecycle coordinator remains the
only start/stop authority, with generation/PID fencing, duplicate-start
rejection, approval binding, clean-stop behavior, and monitor-handoff blocking
for active positions. The raw controller/report location is restricted external
storage; no market session was launched in this phase.

Fresh pre-freeze reconciliation was `READY_CANONICAL_ACTIVE` with no issue
codes, no orders, and zero OPEN/EXIT_PENDING positions. Production `data/**`
was byte-for-byte unchanged by the preparation checks. The full regression
evidence remains the Phase 4 zero-failure run because Phase 5 changed only
tracked documentation, not any digest-covered runtime source.

## One-start Block 6 completion

Block 6 resolved BAK-001, BAK-002, and BAK-003 with strict rollback archive
member validation, disabled in-place production rollback restore, generation
and manifest-bound canonical baseline verification, critical-state fail-closed
corruption handling, and legacy checkpoint exclusion of mutable runtime state.
The Block 6 full serial suite passed with `7328 passed, 167 warnings` in
1907.99 seconds. Production data and logs were unchanged by manifest
comparison. Fresh reconciliation after the suite remained
`READY_CANONICAL_ACTIVE` with integrity `ok`, projection and operation-identity
health `OK`, no issue codes or unexpected orders, and zero OPEN/EXIT_PENDING
positions.

The runtime-source digest at Block 6 completion was
`35f6a656dbe270bb541eed5cccd45316c4fad584202090f573629457335a158f`; it was not
a burn-in candidate freeze. At that historical point Phase 5 remained
invalidated and Phase 6 remained prohibited pending the later Block 7 closure
and Phase 1-5 requalification.

## One-start Block 7 completion

Block 7 resolved REL-001, EVID-001, and HIST-001. Startup dependency handling
now fails closed without package-manager installation, the release manifest
binds exact runtime interpreter and installed-file evidence, burn-in daily
summaries are injected-input-only and sanitized, reconciliation reports use
approved-root no-follow exclusive mode-0600 writes, and history pagination,
tailing, and compaction are bounded and generation-locked.

The Block 7 full serial suite passed with `7335 passed, 167 warnings` in
1909.42 seconds. Production data and logs were unchanged by manifest
comparison. Fresh reconciliation after the suite remained
`READY_CANONICAL_ACTIVE` with integrity `ok`, projection and operation-identity
health `OK`, no issue codes or unexpected orders, and zero OPEN/EXIT_PENDING
positions.

The runtime-source digest at Block 7 completion was
`e55ba5d6e30d2b64eb34957df403d9a94d615884c82324458addc86d9aed5f96`; it was not
a burn-in candidate freeze until the later r2 candidate preparation, which was
subsequently invalidated by the Phase 6 startup lifecycle repair.

## Phase 1-5 r3 requalification

Repair closure audit verdict:
`CLEAN_FOR_PHASE1_TO_PHASE5_REQUALIFICATION`.

The first supervised Session-1 start attempt under
`paper-burn-in-candidate-r2` is not counted. The outer canonical controller
launched the session, but the runtime exited with zero cycles and zero paper
orders because the session loop invoked a nested `start_paper_session()` and
hit the duplicate `nse-paper-session` guard. The repair in
`phase6-session-start-lifecycle-fix-v1` makes active session-loop lease
statuses block nested starts as `PAPER_SESSION_ALREADY_RUNNING`.

Completed r3 requalification tags:

- `phase6-session-start-lifecycle-fix-v1`
- `canonical-active-readiness-verified-r3`
- `canonical-offline-recovery-drills-r3`
- `canonical-active-startup-smoke-r3`
- `canonical-runtime-performance-baseline-r3`

The bounded r3 startup smoke passed with post-smoke reconciliation
`READY_CANONICAL_ACTIVE`, no issue codes, zero orders, zero OPEN positions, and
zero EXIT_PENDING positions. Provider network access, candidate approval, and
order creation remained blocked by the smoke contract. The lifecycle lease and
monitor ownership were released. No real broker/provider/order path was
invoked.

The r3 runtime-source digest is
`bcc1a1f99baf6fc540e1635cfa4aaf341b18edc5cd27a7756b49851ba6b2f645`.

## Next action

Create immutable r3 burn-in preparation and candidate tags:
`supervised-paper-burn-in-prepared-r3` and `paper-burn-in-candidate-r3`, then
regenerate the supervised PAPER Session-1 operator gate for r3. Do not reuse the
consumed r2 gate. Do not count Session 1 until a valid supervised PAPER runtime
session produces qualifying evidence. Do not start runtime, provider, API,
monitor, session, tmux, auto-approval, trading, or burn-in activity without the
required Phase 6 operator authorization lines.

## 2026-07-21 — Phase 6–10 architecture closeout

All planned operator-independent architecture for Phases 6 through 10 is implemented. The reusable tracked authority is under `app/paper_architecture/`, exposed through `scripts/paper_architecture_cli.py` and the `nse-paper-*` wrapper family. The external `nse-paper-completiond` and `validationd` packages coordinate durable state and evidence but do not replace canonical SQLite, lifecycle, monitor, provider, Final30, or reconciliation authorities.

The closeout self-audit and first full validation repaired five additional non-market defects: EOD position-date filtering now converts valid timestamps to IST and blocks missing date evidence, daily auth metadata validation is no longer unreachable, stale UTC-date EOD fixtures now use the explicit IST contract, the deferred validation queue is bound to one exact architecture HEAD/runtime/qualification-tree/workspace across all jobs, and queue replacement now archives a failed terminal marker under the same exclusive lock before safely re-enabling systemd validation. Focused architecture, provider, lifecycle, canonical, Final30, API, source-safety, compile, no-launch, and systemd-unit checks are green.

The prior r6 candidate is invalid because runtime source changed. The architecture digest is `106799c75592c8c72a36dfd15764b30cebacedfe05c089f25d71ca36a1a6adb8`. Do not use r6 gates or permits. The first architecture-current suite exposed two stale fixtures (`7494 passed, 2 failed`); both are corrected and a fresh full serial suite, reconciliation, and next paired candidate/prepared tags remain gated through the complete-tree-bound durable validation queue. No new candidate may be used until those gates pass.

Current verdict: `ARCHITECTURE_COMPLETE_PENDING_OPERATIONAL_VALIDATION`. No qualifying supervised or unattended session has been fabricated or credited.
