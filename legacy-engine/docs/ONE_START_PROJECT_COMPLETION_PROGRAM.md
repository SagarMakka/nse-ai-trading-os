# NSE PAPER ENGINE — ONE-START FINAL COMPLETION CAMPAIGN

Program version: 1.0

This document is the static campaign contract for completing the NSE PAPER Trading Engine stabilization and qualification program from the verified repository state current at campaign start.

The campaign is complete only when the final verdict is:

`PROJECT_COMPLETE_PAPER_ONLY`

Do not declare completion earlier.

## Mission

Complete the remaining NSE PAPER Trading Engine stabilization and qualification program in one continuous campaign, continuing automatically through:

1. all remaining pre-burn-in audit repairs;
2. final red-team closure audit;
3. combined Phase 1–5 requalification;
4. new runtime-source freeze and burn-in candidate;
5. operator-gated supervised PAPER burn-in;
6. operational recovery drills;
7. final supervised readiness audit;
8. operator-gated limited unattended PAPER pilot;
9. final PAPER-only production certification.

Do not claim a test, market session, runtime scenario, or operational property unless supporting evidence actually exists.

## One-start behavior

1. Maintain this file as the static program contract.
2. Maintain live campaign state outside Git under `/root/nse-trading-engine-backups/one-start-completion-campaign/`.
3. After this file exists, use it and the external state as the continuing source of campaign instructions.
4. Do not require the operator to paste another repair prompt.
5. Do not stop after a successful repair block.
6. Continue to the next block automatically.
7. Pause only when exact operator runtime authorization is required, exact operator market-session authorization is required, an unknown runtime/writer process exists, production economic state requires human reconciliation, a real broker path is approached, or a safety-critical ambiguity cannot be resolved without explicit operator decision.
8. At an operator gate, remain in the same Codex session and request only the exact authorization or evidence text required.
9. Keep the Codex session suitable for running inside tmux across laptop disconnections.

## Current verified baseline

- Expected starting HEAD: `aea70638f21c49a9da89f08560617fa3c2b52982`
- Expected exact tag at HEAD: `pre-burn-in-repair-exec-006-v1`
- Latest verified full serial pytest: `7288 passed, 167 warnings in 2159.61 seconds`, exit code `0`
- Resolved findings: `TEST-001`, `TEST-002`, `TEST-003`, `EXEC-001`, `EXEC-002`, `EXEC-003`, `EXEC-004`, `EXEC-005`, `EXEC-006`
- Current reported remaining findings: `13 P1`, `8 P2`
- Current runtime-source digest: `15b108f9c74244b3ab9c1c5885f15a82a3d7e3710f95df532b2d169cb23a414a`

Current canonical execution state:

- PAPER ONLY
- real broker execution permanently disabled
- canonical SQLite ACTIVE
- integrity OK
- schema version 1
- canonical generation `f17a76ff32da07ca5bd628e0`
- activation manifest `MIGRATION:67829f5decef21ce2c52e9a0`
- JSON execution state `PROJECTION_ONLY`
- projection health OK
- operation-identity health OK
- silent JSON fallback prohibited
- zero orders
- zero OPEN positions
- zero EXIT_PENDING positions
- reconciliation `READY_CANONICAL_ACTIVE`
- issue codes: none

Current phase state:

- Previous Phase 5 candidate invalidated by later runtime-source repairs.
- Phase 6 not started.
- Old tags remain historical and immutable.
- A new candidate revision is required after requalification.

Known unrelated working-tree item:

- Do not stage, edit, delete, or absorb `docs/PERMANENT_BROWSER_ACCESS.md`.

Production `data/**` is expected to contain pre-existing operational dirt. Do not stage or normalize it.

## Absolute safety contract

- PAPER ONLY.
- Never enable live trading.
- Never restore a real broker-order path.
- Never call a real broker order endpoint.
- Never place a real order.
- Never silently fall back from canonical SQLite to JSON.
- Never make JSON execution projections authoritative.
- Never invent, infer, normalize, or repair missing economic history without an explicit reconciled source.
- Never silently default missing P&L, price, quantity, timestamp, identity, or evidence to zero or another fabricated value.
- Never weaken Final30, freshness, disagreement, monitor ownership, API authentication, idempotency, transaction, projection, lifecycle, or reconciliation gates to make tests pass.
- Never change strategy scoring, setup logic, risk limits, SL/target geometry, position sizing, or profitability logic.
- Never access, source, print, copy, modify, or stage `.env`.
- Never expose credentials, provider tokens, API control tokens, browser-auth state, or approval secrets.
- Never stage `data/**`.
- Never stage logs, raw runtime reports, SQLite WAL/SHM files, tokens, backups, or browser-auth state.
- Never use `git add .`.
- Never move or delete an existing tag.
- Never use `git reset --hard` or routine checkout to an old tag in the production working tree.
- Never use pytest-xdist on this host.
- Never run parallel pytest.
- Never run `pytest -n auto`.
- Never run speculative performance profiling.
- Never start duplicate full pytest runs.
- Never start Phase 6 before all mandatory audit blockers are resolved and Phase 1–5 are requalified.
- Never allow Codex context loss to leave an unmanaged runtime process.
- Never start runtime commands prohibited by repository `AGENTS.md`.
- Runtime commands requiring human/operator execution must be presented as exact bounded commands and verified afterward.

Repository `AGENTS.md` adds these hard restrictions:

- Do not run `nse-start`.
- Do not run `nse-auto-healer --once`.
- Do not run `paper-auto-approval/start`.
- Do not start or kill tmux sessions.
- Do not read, print, copy, summarize, or modify `.env`.
- Do not edit `data/*.json` runtime files.
- Do not place paper orders or live orders.
- Do not call broker order paths or Dhan provider calls.
- Do not run runtime trading/session commands, auto-approval commands, order/position mutations, or risk-limit changes.

Where this program conflicts with `AGENTS.md`, use the stricter safety rule. In particular, agent-run tmux full-suite commands and runtime/session commands are not allowed unless repository policy is explicitly changed by an authorized safety authority.

## Host and test policy

Current host:

- 1 vCPU
- approximately 1.9 GiB RAM
- 4 GiB swap

Parallel pytest was evaluated and rejected.

Canonical full-suite command:

```bash
venv/bin/python -m pytest -q
```

Full serial pytest policy:

- no baseline full suite before editing;
- focused tests first;
- broad tests second;
- source-safety and stale-fixture sweep before full suite;
- one detached serial full suite per repair block, unless repository policy forbids tmux start, in which case pause at the operator/full-suite gate with exact command or use an approved safe equivalent;
- a second full suite is allowed only after the first exposed a concrete defect that has been reproduced and corrected;
- no blind retries;
- no xdist;
- no streamed full-suite output into the model context.

## Persistent campaign state

External state root:

`/root/nse-trading-engine-backups/one-start-completion-campaign/`

Permissions:

- directories: `0700`
- files: `0600`

Maintain:

- `state.json`
- `campaign.lock`
- `findings-status.json`
- `blocks/`
- `runs/`
- `reports/`
- `operator-gates/`
- `backups/`
- `burn-in/`
- `unattended-pilot/`

Use an exclusive campaign lock.

State statuses include:

- `INITIALIZING`
- `REPAIR_BLOCK_IN_PROGRESS`
- `REPAIR_BLOCK_WAITING_FOR_FULL_SUITE`
- `REPAIR_BLOCK_COMPLETE`
- `CLOSURE_AUDIT`
- `REQUALIFICATION_IN_PROGRESS`
- `WAITING_FOR_OPERATOR_SMOKE`
- `BURN_IN_PREPARED`
- `WAITING_FOR_SUPERVISED_SESSION`
- `SUPERVISED_SESSION_ACTIVE`
- `RECOVERY_DRILLS`
- `READINESS_AUDIT`
- `WAITING_FOR_UNATTENDED_PILOT`
- `UNATTENDED_PILOT_ACTIVE`
- `FINAL_CERTIFICATION`
- `BLOCKED`
- `INCONCLUSIVE`
- `PROJECT_COMPLETE`

External state must record at least:

```json
{
  "schema_version": 1,
  "program": "NSE_PAPER_ENGINE_ONE_START_FINAL_COMPLETION",
  "program_status": "",
  "current_block": "",
  "current_subwave": "",
  "starting_head": "",
  "current_head": "",
  "tags_at_head": [],
  "runtime_source_digest": "",
  "latest_full_pytest": {},
  "resolved_findings": [],
  "remaining_findings": [],
  "blockers": [],
  "pending_command": null,
  "canonical_sqlite": {},
  "reconciliation": {},
  "source_freeze": {},
  "supervised_sessions": [],
  "unattended_sessions": [],
  "operator_authorization_required": false,
  "required_authorization_text": null,
  "next_action": "",
  "updated_at_utc": ""
}
```

Write state atomically using temporary file, fsync, rename, and parent-directory fsync.

After every meaningful sub-step:

- update external state;
- save a concise progress note;
- save changed-file list;
- save targeted-test evidence;
- save a restricted patch if work remains uncommitted;
- save exact next action.

## Context and usage discipline

1. Do not repeatedly summarize the entire repository.
2. Do not repeatedly re-read unchanged files.
3. Build one reusable source/call-path index at campaign start.
4. Use `rg`, `git grep`, targeted opens, and current diffs.
5. Store detailed evidence in files rather than printing it into conversation.
6. Keep visible progress summaries concise.
7. Use a maximum of four read-only subagents concurrently.
8. Subagents may inspect and run isolated tests but may not edit.
9. Main orchestrator alone edits files.
10. Do not use Ultra subagents for trivial mechanical changes.
11. Do not stream pytest dots into model context.
12. Read only exit code, final summary, failures, and relevant tracebacks.
13. Reuse deterministic evidence only while source digest and affected contracts remain unchanged.
14. Do not run full pytest for a subwave; run it once at block end.
15. Use targeted `--maxfail=1` where appropriate during defect reproduction.
16. Do not run test profiling.
17. Do not retry passing tests without a dependency-based reason.

## Campaign initialization

Before changes:

1. Verify repository root, HEAD, tag, working tree, current branch, active processes, tmux sessions, pytest processes, and runtime/session/monitor/API/provider processes.
2. Read `AGENTS.md`, `audit_findings.json`, audit checkpoint, `PRE_BURN_IN_RED_TEAM_AUDIT.md`, `PROJECT_MASTER_HANDOFF.md`, `STABILIZATION_PROGRESS_LOG.md`, latest re-baseline report, and EXEC-004/005/006 evidence.
3. Verify read-only canonical SQLite ACTIVE, integrity OK, projection health OK, operation identity health OK, reconciliation `READY_CANONICAL_ACTIVE`, zero issue codes/orders/OPEN/EXIT_PENDING, and runtime digest matches baseline.
4. Identify all pre-existing working-tree dirt.
5. Create campaign state and lock.
6. Save this complete program in `docs/ONE_START_PROJECT_COMPLETION_PROGRAM.md`.
7. Create a source and finding dependency index under the external campaign root.

## Read-only specialist policy

At campaign start, use independent read-only specialists where available to validate planned finding grouping:

- test determinism/release specialist;
- accounting/lifecycle/entry specialist;
- market-data/API specialist;
- backup/evidence/history specialist.

They must independently report exact finding IDs, affected files/functions, shared root causes, dependency risks, block coherence, and whether any finding is already resolved by current source. They must not edit.

If subagent tooling is unavailable, the main orchestrator performs the same read-only validation and records that limitation in external evidence.

Do not reopen already verified `EXEC-001` through `EXEC-006` unless current evidence directly contradicts their repaired invariants.

## Repair block plan

### Block 1 — Test qualification

Primary finding: `TEST-004`

Scope:

- timezone determinism
- locale determinism
- hash-seed determinism
- PID and process-identity fixtures
- host-utility behavior
- source-tree cache confinement
- remaining proxy/source-safety assertions
- any still-open lifecycle/determinism criteria not already resolved by `TEST-001/002/003`

Required outcome:

- tests produce equivalent outcomes under controlled timezone, locale, hash seed, and process fixtures;
- no source-tree cache writes;
- no production-state/log/process/network leak;
- no broad allowlist;
- no hidden order dependency.

Suggested tag: `pre-burn-in-block-test-qualification-v1`

### Block 2 — Daily accounting authority

Primary finding: `ACCOUNT-001`

Scope:

- daily realized P&L authority
- gross/net/charges vocabulary
- trade counts
- date buckets
- stale cleanup
- day rollover
- EOD accounting consistency
- closed canonical history
- projection/accounting reconciliation

Required outcome:

- one authoritative accounting contract;
- no silent reset;
- no double count;
- no stale cleanup rewriting economic history;
- rollover preserves prior-day evidence;
- reconciliation independently verifies totals.

Suggested tag: `pre-burn-in-block-accounting-authority-v1`

### Block 3 — Generation-bound lifecycle and atomic entry

Findings:

- `LC-001`
- `LC-003`
- `BURN-001`
- `API-002`
- `ENTRY-001`
- `LC-002`
- `API-003`
- `ENTRY-002`

Treat subordinate IDs as symptoms only where audit evidence proves the shared root.

Scope:

- one session-generation authority
- start admission
- duplicate-start prevention
- session lease
- approval generation
- monitor ownership
- shutdown/handoff
- emergency stop
- burn-session authorization
- API runtime start/stop boundary
- approval reservation
- risk/capacity reservation
- canonical entry commit
- compensation on partial failure
- exact idempotency and generation semantics

Required outcome:

- startup, approval, entry, monitor ownership, stop, emergency halt, and handoff are generation-bound;
- no state file alone proves activity;
- no approval exists without matching active generation;
- no split approval/order/position commit;
- no entry if monitor protection cannot be established;
- failed startup/entry compensates cleanly.

Suggested tag: `pre-burn-in-block-lifecycle-entry-v1`

### Block 4 — Market-event provenance and provider safety

Findings:

- `MD-001`
- `MD-002`
- `MD-003`

Scope:

- exchange event time
- receive/fetch time separation
- completed candle semantics
- pre-entry evidence
- previous-session/future evidence
- Dhan/Zerodha normalization
- disagreement
- provider-wide versus symbol failures
- cooldown
- request budget
- emergency evidence
- protection reporting

Required outcome:

- stale, incomplete, pre-entry, wrong-date, future, fetch-time-only, or disagreeing evidence cannot authorize a normal exit or entry readiness;
- backup provider is usable only with valid event evidence;
- provider-wide incidents do not inflate per-symbol failures;
- emergency evidence remains explicitly separate.

Suggested tag: `pre-burn-in-block-market-data-v1`

### Block 5 — API observation, bounded work, and security

Findings:

- `API-001`
- `API-004`

Scope:

- pure GET/status behavior
- explicit command/mutation boundary
- worker pool bounds
- timeout/circuit behavior
- authentication fail-closed
- authorization scopes
- loopback/forwarded-client handling
- browser-origin controls
- provider refresh POST boundary
- error/result sanitation
- no secret logging
- no unbounded API work

Required outcome:

- GET/status paths do not write, refresh, heal, start, or call providers;
- mutation paths require correct scope;
- missing/malformed configuration fails closed;
- workers are bounded and cleanly shut down;
- no uncontrolled background work remains.

Suggested tag: `pre-burn-in-block-api-boundary-v1`

### Block 6 — Backup authority and recovery provenance

Findings:

- `BAK-001`
- `BAK-002`
- `BAK-003`

Scope:

- canonical SQLite-consistent backup
- WAL-safe capture
- generation/manifest binding
- source digest
- activation marker
- projection consistency
- restore path safety
- archive traversal/symlink safety
- secret exclusion
- incompatible restore rejection
- production overwrite prevention
- rollback evidence

Required outcome:

- backup proves exact canonical generation and schema;
- restore cannot escape destination;
- restore cannot overwrite production casually;
- inconsistent or stale backup fails closed;
- backup contains no secrets;
- restored state reconciles before use.

Suggested tag: `pre-burn-in-block-backup-authority-v1`

### Block 7 — Immutable release, evidence confinement, and history safety

Findings:

- `REL-001`
- `EVID-001`
- `HIST-001`

`HIST-001` was previously conditionally deferable but must be resolved before the new source freeze.

Scope:

- immutable Python/dependency environment
- no package installation during runtime
- exact release manifest
- current source digest
- safe evidence/report locations
- restrictive permissions
- no raw secret/economic payload in Git
- bounded history reads
- safe compaction/archive
- concurrency-safe history access
- no unbounded status/API response
- no loss of required audit evidence

Required outcome:

- operational runtime environment cannot drift silently;
- evidence is confined outside production state and Git as appropriate;
- history remains bounded and recoverable;
- compaction cannot race with active writers;
- audit requirements are preserved.

Suggested tag: `pre-burn-in-block-release-evidence-history-v1`

## Block coherence rule

Before each block:

1. Verify every included finding from current audit evidence.
2. Close without code only when current source plus deterministic evidence proves resolution.
3. Remove duplicate symptoms only with proof.
4. If a planned block contains unrelated root causes, split it internally into sequential subwaves but keep one block-level full-suite gate only when the combined block remains operationally coherent.
5. Do not exceed documented block scope.
6. Do not begin work from the next block until current block is released.

## Repair subwave contract

For each subwave inside a block:

1. Inspect current source and call paths.
2. Reproduce defect in isolated temporary state.
3. Add failing regression test first.
4. Implement smallest coherent correction.
5. Run exact regression tests.
6. Run affected subsystem tests.
7. Run block-level broad tests.
8. Update exact source-safety allowlists for every intentionally modified protected existing file.
9. Update stale fixtures and benchmark helpers that use changed contracts.
10. Save patch and evidence externally.
11. Do not run full pytest yet.
12. Continue to next subwave in the same block.

## Pre-full-suite contract sweep

Before every block-level full pytest:

1. Enumerate all changed tracked and untracked source/test/doc files.
2. Verify no unrelated files changed.
3. Search every changed public/internal contract for all call sites using `rg` and `git grep`.
4. Run all benchmark/fixture tests calling changed APIs.
5. Run all source-safety files A–D.
6. Verify exact milestone allowlists: no wildcard, no directory-wide allowance, no `data/**` allowance, no future-file allowance.
7. Run `TEST-001/002/003/004` qualification gates as relevant.
8. Run reconciliation tests.
9. Run canonical-store tests if execution state is affected.
10. Run lifecycle tests if process/session state is affected.
11. Run API purity/security tests if API is affected.
12. Run compile: `python -m compileall -q app scripts tests`
13. Run diff check: `git diff --check -- . ':(exclude)data/**'`
14. Compute before-state manifests for production data, production logs, and `.env` metadata without reading contents.
15. Confirm no prohibited process.

Do not start full pytest until this sweep is green.

## Block-level full pytest

For each block, launch exactly one detached serial full suite from Codex only if repository policy allows tmux start. The intended command shape is:

```bash
tmux new-session -d -s <unique-session> "bash -lc '
  cd /root/nse-trading-engine &&
  umask 077 &&
  set -o pipefail &&
  timeout 4200 venv/bin/python -m pytest -q > <log-path> 2>&1;
  rc=$?;
  printf \"%s\n\" \"$rc\" > <exit-path>;
  exit $rc
'"
```

Requirements:

- log and exit files mode `0600`;
- directory mode `0700`;
- unique tmux name;
- no duplicate pytest;
- no `tee`;
- no streamed dots;
- no xdist.

While pytest runs:

- do not modify the main working tree;
- read-only inspection of next block may occur in temporary clean worktrees if safe;
- do not apply next-block edits;
- periodically check only whether exit file exists and whether process remains alive;
- do not repeatedly tail the log.

After completion read only:

- exit code;
- final summary;
- failing node IDs and relevant tracebacks if nonzero.

If full suite passes:

1. Verify state/log manifests unchanged.
2. Run fresh reconciliation.
3. Commit the current block.
4. Create immutable block tag.
5. Mark only proven findings resolved.
6. Update audit checkpoint, campaign state, handoff, progress log, and report.
7. Continue automatically to the next block.

If full suite fails:

1. Do not discard block work.
2. Classify exact failure.
3. Determine whether it is a real regression, stale fixture, source-safety allowlist omission, test isolation leak, contract mismatch, or unrelated pre-existing defect.
4. Reproduce targeted.
5. Fix smallest cause.
6. Rerun targeted/broad/pre-full sweep.
7. Launch one corrective full suite.
8. Do not blindly retry.
9. Remain within the same block.

## Block release commit policy

Do not commit a block before full pytest passes.

After pass:

- stage explicitly;
- never use `git add .`;
- exclude data, logs, raw reports, backups, tokens, `.env`, SQLite runtime files, and unrelated docs;
- create one block commit;
- create one immutable block tag;
- update exact findings dispositions;
- continue automatically.

If a proposed tag exists elsewhere, do not move/delete it; create `-r2`, then `-r3`, as needed.

## Final repair closure audit

After Blocks 1–7:

1. Perform a complete read-only re-baseline of `audit_findings.json`.
2. Verify every P0/P1/P2 finding as resolved, duplicate and closed with evidence, or explicitly blocked.
3. No Phase-6 blocker may remain.
4. Run fresh canonical reconciliation.
5. Verify SQLite ACTIVE, integrity OK, projection OK, operation identity OK, accounting OK, migration/backup identity OK, lifecycle inactive/clean, zero issue codes, and zero unexpected orders/open/pending positions.
6. Run one closure-focused broad matrix.
7. Do not start Phase 6 yet.

Required verdict: `CLEAN_FOR_PHASE1_TO_PHASE5_REQUALIFICATION`

If not clean, continue automatically with the smallest remaining repair wave. Do not ask the operator for another repair prompt.

## Combined Phase 1–5 requalification

### Requalification 1 — Canonical active readiness

Verify active canonical SQLite, schema/generation/manifest, no fallback, projection-only JSON, operation identity, accounting, reconciliation, diagnostics, and persistent canonical-active backup.

Create immutable revision tag `canonical-active-readiness-verified-r2`, or next available revision.

### Requalification 2 — Offline failure and recovery

Rerun affected offline drills:

- missing/corrupt DB
- activation marker
- schema/generation mismatch
- projection divergence
- legacy writer rejection
- transaction rollback
- idempotent replay
- migration replay/conflict
- close/accounting recovery
- backup restore
- WAL recovery
- lifecycle and provider fixtures
- API degraded-state behavior

Create immutable revision tag `canonical-offline-recovery-drills-r2`, or next available revision.

### Requalification 3 — Controlled startup smoke

Repository policy may prohibit agent-run runtime commands. Prepare and verify the bounded smoke command.

At this gate:

- do not exit the Codex session;
- set state `WAITING_FOR_OPERATOR_SMOKE`;
- print exact command, timeout, evidence directory, expected files, and emergency stop;
- request exactly `OPERATOR_AUTHORIZATION: RUN_CANONICAL_ACTIVE_STARTUP_SMOKE_R2`;
- wait for the operator to execute it in another terminal.

After operator returns evidence in the same Codex session:

- verify exit code `0`;
- verify smoke passed;
- verify no economic state;
- verify no residue;
- run post-smoke reconciliation;
- create immutable revision tag `canonical-active-startup-smoke-r2`, or next available revision.

### Requalification 4 — Performance baseline

Run deterministic fixture-only performance characterization. Do not optimize without demonstrated pathology.

Verify:

- status/read-only latency
- canonical transaction latency
- projection latency
- reconciliation
- bounded history
- instrument lookup
- startup-smoke duration

Create immutable revision tag `canonical-runtime-performance-baseline-r2`, or next available revision.

### Requalification 5 — Burn-in preparation and source freeze

Create/update:

- supervised burn-in plan
- burn-in log
- operator runbook
- emergency stop
- pre-session readiness
- post-session reconciliation
- secure report directory
- durable session controller
- hard session deadline
- source-change invalidation rules

Calculate final runtime-source digest over all runtime artifacts.

Create immutable tags:

- `supervised-paper-burn-in-prepared-r2`
- `paper-burn-in-candidate-r2`

Use higher revision if tags already exist.

## Final pre-burn-in full suite

After all requalification changes:

1. Run one final complete serial pytest.
2. Require zero failures.
3. Verify data/log manifests.
4. Verify reconciliation.
5. Verify runtime digest.
6. Verify all source-safety and release manifests.
7. Commit/tag only after pass.

## Phase 6 — Supervised PAPER burn-in

Remain in the same Codex campaign.

Minimum:

- 5 successful supervised NSE PAPER sessions;
- same frozen runtime-source digest;
- distinct trading dates.

Required evidence:

- normal startup/shutdown
- natural no-trade session
- natural PAPER entry
- natural PAPER exit
- complete order → position → exit → P&L → audit canonical lifecycle
- projection consistency
- no duplicate economic events
- monitor ownership
- session-bound approval
- EOD
- next-day rollover
- Dhan-primary behavior
- controlled Zerodha fallback evidence
- clean daily reconciliation

Do not force a trade.

To start supervised session `N`, require exactly:

```text
OPERATOR_AUTHORIZATION: RUN_SUPERVISED_PAPER_SESSION_<N>
OPERATOR_CONFIRMATION: PRESENT_AND_MONITORING
OPERATOR_EMERGENCY_STOP_READY: YES
OPERATOR_SESSION_DATE_IST: <YYYY-MM-DD>
```

At this gate, remain in the same Codex session, request the lines, and wait.

The runtime controller must:

- survive Codex terminal/context interruption;
- record PID/start identity/generation;
- have hard deadline;
- provide emergency stop;
- prevent duplicate start;
- stop on canonical/projection/monitor/fallback safety violations.

After every session:

- clean stop;
- reconciliation;
- projection verification;
- P&L/idempotency verification;
- secure evidence;
- sanitized log;
- focused tests;
- one full serial pytest only when source changed;
- no runtime-state commit to Git.

Any production runtime-source fix invalidates all burn-in session counts, returns campaign to requalification, and requires a new candidate revision.

After qualification create immutable tag `supervised-paper-burn-in-verified-r2`, or next available revision.

## Phase 7 — Operational recovery drills

After supervised burn-in:

- flat restart
- duplicate startup
- stale PID
- PID reuse
- monitor lease
- approval generation
- controller interruption
- projection failure
- SQLite WAL recovery
- provider degradation
- backup restore in temporary state
- emergency-stop runbook
- disk-space warning

Production flat-runtime drills require:

`OPERATOR_AUTHORIZATION: RUN_FLAT_OPERATIONAL_RECOVERY_DRILLS_R2`

Remain in the same session and wait for authorization.

Create immutable tag `canonical-operational-recovery-drills-r2`, or next available revision.

## Phase 8 — Final supervised readiness audit

Verify:

- no unresolved P0/P1/P2 burn-in blockers
- canonical authority
- no fallback
- transaction atomicity
- one transition owner
- one lifecycle coordinator
- monitor ownership
- typed ExitQuote
- Final30 authority
- API security/purity
- accounting
- backup/recovery
- release environment
- evidence confinement
- bounded histories
- supervised sessions
- recovery drills
- full pytest
- reconciliation

Create `docs/PAPER_RUNTIME_READINESS_CERTIFICATE.md`.

Allowed verdicts:

- `READY_FOR_SUPERVISED_AUTONOMOUS_PAPER_OPERATION`
- `READY_FOR_LIMITED_UNATTENDED_PAPER_PILOT`
- `BLOCKED`
- `INCONCLUSIVE`

Proceed to Phase 9 only if verdict is `READY_FOR_LIMITED_UNATTENDED_PAPER_PILOT` and operator provides:

`OPERATOR_DECISION: PROCEED_LIMITED_UNATTENDED_PAPER_PILOT`

## Phase 9 — Limited unattended PAPER pilot

Minimum:

- 3 successful unattended PAPER sessions;
- same frozen source digest;
- distinct trading dates;
- operator reachable for emergencies;
- no routine intervention;
- hard deadline/watchdog;
- daily reconciliation.

For session `N`, require:

```text
OPERATOR_AUTHORIZATION: RUN_LIMITED_UNATTENDED_PAPER_PILOT_SESSION_<N>
OPERATOR_ACKNOWLEDGEMENT: PAPER_ONLY_AUTONOMY_RISK_ACCEPTED
OPERATOR_EMERGENCY_CONTACT_AVAILABLE: YES
OPERATOR_SESSION_DATE_IST: <YYYY-MM-DD>
```

After three successful sessions create immutable tag `limited-unattended-paper-pilot-verified-r2`, or next available revision.

## Phase 10 — Final project certification

Verify final:

- source digest
- HEAD/tags
- SQLite integrity/generation
- activation marker
- projection
- operation identity
- accounting
- API
- Final30
- lifecycle
- monitor
- supervised burn-in
- unattended pilot
- recovery
- backups
- release manifest
- operator docs
- full pytest
- final reconciliation

Create `docs/PAPER_RUNTIME_PRODUCTION_CERTIFICATE.md`.

Create persistent final backup:

`/root/nse-trading-engine-backups/nse-paper-production-grade-<UTC_TIMESTAMP>/`

Include:

- full Git bundle
- consistent canonical SQLite backup
- activation marker
- required projections
- schema/generation manifest
- source digest
- reconciliation
- test summary
- readiness certificate
- operator runbook
- rollback runbook

Exclude secrets.

Final verdict must be:

`PROJECT_COMPLETE_PAPER_ONLY`

Final commit:

`Certify production grade NSE PAPER runtime`

Final immutable tag:

`nse-paper-runtime-production-grade-v1`, or next immutable revision if already used.

Only then set campaign state:

`PROJECT_COMPLETE`

## Final operational rules

- Do not automatically begin strategy innovation after completion.
- Do not enable live trading.
- Do not modify live-order hard-disable.
- Add performance/innovation items only to a post-completion backlog.
- Keep PAPER-only safety permanent.

## Failure handling

If any targeted or full test fails:

- remain in current block;
- reproduce exact cause;
- fix smallest issue;
- rerun targeted gates;
- rerun block full suite;
- do not advance.

If source-safety fails:

- update only exact milestone allowlists;
- no wildcard;
- no data allowance;
- no broad directory allowance.

If a fixture is stale:

- update fixture to current strict contract;
- do not weaken production validation.

If an unexpected runtime process exists:

- do not kill automatically;
- stop and report exact PID/identity.

If operator evidence is incomplete:

- remain at the gate;
- request exact missing evidence;
- do not advance.

If economic state is inconsistent:

- stop;
- preserve evidence;
- require explicit human reconciliation;
- do not invent history.

## Visible progress reporting

Keep visible responses concise.

After every block report only:

- block name;
- findings resolved;
- full pytest result;
- commit/tag;
- current remaining counts;
- next block.

Store detailed evidence externally.

Do not print long test logs unless a failure requires a traceback.

## Final response

When campaign reaches `PROJECT_COMPLETE`, report:

- final HEAD;
- final tag;
- runtime-source digest;
- canonical generation;
- full pytest result;
- supervised session count;
- unattended pilot count;
- reconciliation result;
- persistent backup path;
- final certificate path;
- explicit confirmation:
  - PAPER ONLY;
  - real broker execution permanently disabled;
  - no unresolved P0/P1/P2 burn-in blocker;
  - project status `PROJECT_COMPLETE_PAPER_ONLY`.
