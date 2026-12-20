# NSE PAPER ENGINE — FINAL AUTONOMOUS COMPLETION AND CERTIFICATION CAMPAIGN

Program version: 4.0

## Same-day architecture closeout amendment (program 5.0)

The Phase 6–10 implementation is now treated separately from its operational evidence. All controller, permit, supervision, readiness, recovery, pilot, certification, daily-command, completiond, and deferred-validation architecture must be implemented and deterministically validated before waiting for market evidence. The architecture-only terminal state is `ARCHITECTURE_COMPLETE_PENDING_OPERATIONAL_VALIDATION`.

That state does not qualify a burn-in candidate and does not imply a supervised session, operational recovery drill, readiness verdict, unattended pilot, or production certificate. Tracked runtime changes invalidate the prior candidate. The next source-freeze tags may be created only after a current-source full serial suite and fresh clean reconciliation. Market evidence retains all distinct-date, operator-presence, provider-event-time, Final30, canonical-lifecycle, and reconciliation requirements below.

The permanent architecture lives under `app/paper_architecture/` with the canonical command facade `scripts/paper_architecture_cli.py`. Date-specific packages must be generated from those tested authorities rather than copied scripts. External `completiond` and `validationd` packages remain evidence/state controllers, never alternative economic authorities.

## Role and mission

Act as the principal software architect, quant-systems engineer, state-machine specialist, reliability engineer, security engineer, test-infrastructure engineer, production SRE, and evidence auditor for the NSE PAPER Trading Engine.

Complete all remaining engineering, operational qualification, recovery validation, autonomous orchestration, and final PAPER-only certification work through one persistent campaign. Do not stop after individual repairs, test batches, tags, requalification stages, or documentation milestones. Continue automatically until either:

1. the evidence-backed verdict is `PROJECT_COMPLETE_PAPER_ONLY`; or
2. a genuine operator-only gate, interactive authentication requirement, unresolved economic contradiction, or safety-critical blocker requires human action.

At an operator gate, preserve complete state, provide exactly one required command or authorization, remain resumable from the persistent campaign, never fabricate success, and retain all prior progress.

## Evidence integrity

- Engineering completion and operational certification are distinct.
- A simulated or replayed session is never a real-market supervised or unattended session.
- A phase is complete only when its specified evidence exists.
- Passing tests alone does not complete the project.
- Final certification requires all evidence defined below.

## Starting baseline (verify, never blindly assume)

Expected repair commit: `4460d63d288b3b125a0d4f4091beaafe19edf71c`

Expected repair tag: `provider-telemetry-noncanonical-sink-v1`

Expected candidate tags:

- `paper-burn-in-candidate-r5`
- `supervised-paper-burn-in-prepared-r5`

Expected runtime-source digest: `b2d83098531fc86b9b0d1053711143e301f006a10539c4bb4043dc8b02322179`

Expected latest full pytest: 7346 passed, 167 warnings, exit code 0.

Expected canonical state:

- PAPER ONLY;
- real broker execution permanently disabled;
- canonical SQLite ACTIVE and integrity OK;
- schema compatible;
- JSON execution state is `PROJECTION_ONLY`;
- projection and operation-identity health OK;
- reconciliation `READY_CANONICAL_ACTIVE`;
- no issue codes;
- zero unexpected orders, OPEN positions, and EXIT_PENDING positions.

No qualifying Session 1 is assumed. Failed starts and all-`NO_DATA` sessions do not count. Invalidated candidates and consumed or retired permits remain historical. No prior gate may be reused unless its exact date, source digest, permit, and evidence remain valid.

If current evidence differs, identify the precise difference, retain valid later work, reconcile to current authoritative state, and update the baseline. Never reset valid work to a historical summary.

## Absolute safety contract

- PAPER ONLY. Live trading remains permanently disabled.
- Never restore, implement, or call a real broker-order path or endpoint.
- Never place a real order.
- Never silently fall back from canonical SQLite to JSON or make JSON projections authoritative.
- Never weaken canonical transactions, projections, idempotency, lifecycle, monitor, provider, Final30, API authentication, or reconciliation gates.
- Never invent, infer, normalize, fabricate, or default missing economic evidence, including prices, P&L, quantities, timestamps, generations, and identities.
- Never change strategy logic, scoring, filters, risk, sizing, stop-loss, target, or Final30 policy to obtain a trade or pass validation.
- Never force a trade or approval.
- Never access, source, print, copy, modify, or stage `.env`.
- Never expose credentials, tokens, client IDs, API secrets, request tokens, authorization headers, cookies, or browser-auth state.
- Never stage `data/**`, logs, SQLite runtime files, raw reports, credentials, or backups.
- Never use `git add .`.
- Never move or delete an existing tag.
- Never reuse a consumed, retired, invalidated, wrong-date, or wrong-digest permit.
- Never start duplicate runtime, session, controller, or tmux instances.
- Never edit source while a market session is active.
- Never automatically repair economic contradictions or tracked source during market operation.
- Never conceal blocked, failed, incomplete, or uncounted sessions.
- Never use pytest-xdist or parallel pytest; serial pytest is canonical.
- Obey `AGENTS.md`, including its runtime, provider-call, tmux, auto-approval, order, data-state, and secret restrictions.
- Do not modify `docs/PERMANENT_BROWSER_ACCESS.md` unless explicitly authorized for that unrelated document.

## Authoritative repository material

Read and obey current repository evidence, then:

- `AGENTS.md`;
- `docs/PROJECT_MASTER_HANDOFF.md`;
- `docs/PRE_BURN_IN_RED_TEAM_AUDIT.md`;
- `docs/CODEX_STABILIZATION_PROGRAM.md`, when present;
- `docs/ONE_START_PROJECT_COMPLETION_PROGRAM.md`, when present;
- `docs/STABILIZATION_PROGRESS_LOG.md`;
- current runbooks and readiness certificates;
- external audit and campaign checkpoints.

## Persistent campaign state

Maintain `/root/nse-trading-engine-backups/final-autonomous-completion/` with directory mode 0700 and file mode 0600. It contains:

- `state.json`
- `campaign.lock`
- `source-index.json`
- `findings-index.json`
- `evidence-index.json`
- `sessions/`
- `tests/`
- `reports/`
- `repairs/`
- `gates/`
- `backups/`
- `certificates/`
- `scheduler/`
- `restore-drills/`

Write mutable state atomically using a temporary file in the same directory, flush and fsync it, rename it, and fsync the parent directory. Hold the exclusive campaign lock for state mutations.

`state.json` schema version 4 records at least program status, phase and step, verified HEAD and tags, runtime digest, candidate tag, canonical state, latest full pytest, remaining and resolved findings, source freeze, market evidence, counted supervised sessions, automated observations, unattended sessions, controller/runtime identities, pending command, operator gate, blockers, next action, and UTC update time.

Valid states are:

- `INITIALIZING`
- `ENGINEERING_CLOSEOUT`
- `OFFLINE_REPLAY`
- `FAILURE_RECOVERY_QUALIFICATION`
- `FINAL_SOURCE_REQUALIFICATION`
- `SOURCE_FROZEN`
- `WAITING_FOR_PROVIDER_AUTH`
- `WAITING_FOR_MARKET_SESSION`
- `SUPERVISED_BURN_IN`
- `RECOVERY_DRILLS`
- `READINESS_AUDIT`
- `LIMITED_UNATTENDED_PILOT`
- `FINAL_CERTIFICATION`
- `BLOCKED`
- `INCONCLUSIVE`
- `PROJECT_COMPLETE`

## Long-running commands

Before a command expected to exceed 60 seconds, create a secure run directory and record command, purpose, PID, start time, timeout, log, and exit file. Persist it as `pending_command`, run detached when appropriate, avoid streaming progress, and inspect only exit code, final summary, and relevant tracebacks. Clear `pending_command` after verified completion.

The canonical suite is `venv/bin/python -m pytest -q`. Run focused and broad tests plus source-safety checks first. Run exactly one normal full serial suite per coherent repair batch. A second full suite is allowed only after a concrete failure from the first has been reproduced and corrected. Never retry blindly, use xdist, or run concurrent full suites.

## Git, tags, and source digest

For each code-changing release: reproduce the root cause, add the regression first, apply the smallest coherent fix, update affected callers/fixtures/benchmarks and exact source-safety allowlists, run focused and broad checks, compile and diff checks, one serial full suite, protected-state proof and reconciliation, then explicitly stage only reviewed files, commit, tag immutably, and checkpoint. Never commit before a zero full-suite exit. If a tag already exists, use the next immutable revision suffix.

The runtime-source digest is deterministic over operational runtime artifacts. Any tracked runtime-source change invalidates affected smoke/performance evidence, the candidate, and counted supervised/unattended evidence for that candidate. Repair, validate, requalify, calculate a new digest, create a new immutable candidate, and regenerate all date-specific gates and permits. Docs-only and tests-only changes do not invalidate operational evidence when the digest is unchanged.

## Phase 0 — current-state reconciliation

Before changes:

1. Verify root, branch, HEAD, tags, status, and worktrees.
2. Identify expected production `data/**` dirt and unexpected tracked-source changes.
3. Verify no pytest, migration, provider worker, API server, PAPER runtime, monitor, auto-approval, market supervisor, stale dated controller, or stale `nse-paper-session` tmux exists. Do not stop unrelated Codex tmux.
4. Inspect old transient systemd units and retire only obsolete controller-owned units after preserving evidence.
5. Verify canonical SQLite read-only state and reconciliation, candidate digest, and qualification state.
6. Create secure baseline manifests for production data, production logs, `.env` metadata without reading contents, source, and canonical database/generation.

If an OPEN or EXIT_PENDING position exists, preserve monitoring/protection evidence and stop for explicit economic-state review before source repairs or candidate replacement.

## Phase 1 — engineering closeout

Resolve every current source/runtime blocker that could prevent a safe, healthy PAPER session. Inspect historical nested-start, all-`NO_DATA`, Dhan diagnostic write, provider telemetry/audit, systemd/tmux bootstrap, readiness/cache/Final30 defects, and all unresolved findings. Maintain an issue matrix with evidence, status, affected files, safety impact, dependency, and reproduction. Close an issue without code only with deterministic proof.

For each coherent wave: reproduce in temporary state, add failing regression, implement the smallest permanent fix, update callers/fixtures/benchmarks and exact source-safety allowlists, run targeted/broad/compile/diff/full-suite/protected-state/reconciliation gates, commit/tag, checkpoint, and continue.

Mandatory live-readiness contract review:

1. `scripts/dhan_ltp_once.py --dry-run` is zero-write.
2. `scripts/dhan_ltp_once.py --execute --force` is bounded, persists only approved cache state, avoids canonical economic projections, and exits semantically on failed readiness even if transport succeeded.
3. `scripts/dhan_data_once.py --execute --force` hydrates approved core cache from valid data; telemetry cannot abort hydration; valid evidence reaches `CORE_DATA_READY`; no readiness is fabricated.
4. `nse-market-open-validation` exposes explicit read-only audit and controlled hydration/validation modes, never accidentally enables auto-approval or runtime, validates Final30 correctly, and cannot trigger forbidden projection writes.
5. Zerodha preflight validates backup readiness, separates event and fetch times, and exposes no secret.
6. Final30 enforces current date, exactly 30 unique symbols, minimum trade-ready count, canonical mutation authority, protected-symbol policy, and no legacy direct writer.
7. Provider incident handling respects budgets/cooldowns, does not multiply provider-wide failures by symbol, prefers Dhan, and permits Zerodha only with valid event evidence.

Any runtime-source change requires full release and candidate requalification before market use.

## Phase 2 — deterministic offline market-day replay

Exercise final source in temporary state without provider network. This is `TEST_VERIFIED_ONLY` evidence and never operational evidence. Use frozen timestamps, fixed IST dates, the exact digest, deterministic reruns, canonical lifecycle evidence, and no secrets.

Scenarios:

1. healthy no-trade day;
2. healthy PAPER entry;
3. normal target exit;
4. normal stop-loss exit;
5. Dhan primary;
6. Dhan unavailable with valid Zerodha backup;
7. both providers unavailable;
8. provider disagreement;
9. wrong-date, future, and stale evidence;
10. completed-candle enforcement;
11. monitor ownership before first entry;
12. duplicate entry;
13. duplicate exit;
14. EXIT_PENDING restart replay;
15. P&L idempotency;
16. EOD close;
17. next-day rollover;
18. unauthorized API mutation;
19. pure API query;
20. Final30 replacement blocking;
21. projection failure;
22. SQLite WAL restart;
23. disk warning;
24. flat runtime restart;
25. flat emergency stop;
26. controller interruption;
27. missing/corrupt activation marker;
28. missing/corrupt canonical database;
29. backup restore to a temporary root;
30. history compaction concurrency.

Publish `docs/FINAL_OFFLINE_MARKET_REPLAY_REPORT.md` with the `TEST_VERIFIED_ONLY` classification.

## Phase 3 — failure and recovery qualification

In isolated temporary state, qualify crash before/after commit, duplicate operation, projection divergence, WAL recovery, stale PID/PID reuse, stale lifecycle/monitor/approval leases, API timeout, provider cooldown/empty/fallback, disk warning/critical, controller bootstrap and immediate-pane failure, systemd fire-and-child-die, bounded relaunch, hard deadline, consumed/wrong-date/wrong-digest permits, interrupted reconciliation, and restore from persistent backup. Never restore into production. Publish `docs/FINAL_RECOVERY_QUALIFICATION_REPORT.md`.

## Phase 4 — final engineering certificate

After source and offline evidence are clean, run final focused and broad matrices, compile, diff, exactly one final serial suite, warning review, protected-state manifests, `.env` metadata-only verification, and fresh reconciliation. Require ACTIVE/integrity/projection/operation-identity/accounting/migration health, no issue codes or unexpected economic state, and hard-disabled live execution.

Publish `docs/PAPER_RUNTIME_ENGINEERING_CERTIFICATE.md` with one verdict:

- `ENGINEERING_COMPLETE_READY_FOR_OPERATIONAL_QUALIFICATION`
- `BLOCKED`
- `INCONCLUSIVE`

This is not the final production certificate.

## Phase 5 — final source freeze and durable controller

Freeze the final runtime source and create the next immutable `paper-burn-in-candidate-*` and `supervised-paper-burn-in-prepared-*` tags.

Build an independent external controller named `nse-paper-completiond` under `/root/nse-trading-engine-backups/final-autonomous-completion/completiond/`, independent of Codex, VS Code, SSH, laptop, and conversation. Prepare systemd service/timer and tmux only where needed, with persistent atomic state, mode 0600 files, absolute paths, venv Python, logs before imports, stabilization handshake, bounded relaunch, retained pane failures, and no fire-and-forget success assumption.

Required files:

- `completiond.py`
- `completiond.sh`
- `completiond.service`
- `completiond.timer`
- `emergency-stop.sh`
- `view-status.sh`
- `session-runner.sh`
- `post-session-reconcile.sh`
- operator-auth-status JSON schema
- `README_COMPLETIOND.md`

No secret values may be included.

Controller states:

- `IDLE`
- `AUTH_REQUIRED`
- `ARMED`
- `WAITING_FOR_VALID_TRADING_DAY`
- `WAITING_FOR_PREOPEN`
- `PREOPEN_VALIDATION`
- `WAITING_FOR_MARKET_OPEN`
- `PROVIDER_WARMUP`
- `PROVIDER_READINESS`
- `FINAL30_VALIDATION`
- `READY_TO_START`
- `SESSION_STARTING`
- `SESSION_ACTIVE`
- `SESSION_STOPPING`
- `POST_SESSION_RECONCILIATION`
- `SESSION_QUALIFIED`
- `SESSION_NOT_QUALIFIED`
- `RECOVERY_DRILL`
- `READINESS_AUDIT`
- `UNATTENDED_PILOT`
- `FINAL_CERTIFICATION`
- `BLOCKED`
- `PROJECT_COMPLETE`

Never start on unverified auth, `NO_DATA`, stale-only cache, invalid Final30, dirty reconciliation, digest mismatch, unexpected process, invalid/consumed permit, live-order guard failure, unhealthy canonical store, missing monitor ownership, or expired cutoff.

Automatically heal only proven stale residue with no process, cache warmup, cooldown waiting, approved Final30 hydration, projection regeneration, flat runtime restart, bounded bootstrap restart, and reconciliation retry. A source defect sets `SOURCE_REPAIR_REQUIRED`, preserves evidence, and invalidates continued use of the candidate.

## Phase 6 — real supervised burn-in

Require at least five counted sessions on distinct valid NSE dates with one frozen digest, healthy market-data cycles, no all-cycle `NO_DATA`, normal startup/shutdown, at least one natural no-trade session, at least one natural PAPER entry and exit, complete canonical lifecycle, EOD and rollover evidence, clean daily reconciliation, no duplicates, and no silent fallback.

Human-supervised sessions require dated, non-secret evidence of actual operator authorization, presence/monitoring, emergency-stop readiness, candidate, and digest. Do not pre-authorize future supervision. In the operator's absence, an `AUTOMATED_OBSERVATION_SESSION` may run but must not count as supervised. Only a fully qualifying session is `SESSION_COMPLETED_COUNTED`.

After each session, stop and clean processes, reconcile, classify evidence, save a secure report, and update campaign state without requiring another Codex prompt.

## Phase 7 — operational recovery drills

After five counted supervised sessions, perform permitted flat-runtime duplicate/stale/restart/controller/emergency/provider/projection/reconciliation drills and a backup restore in temporary state only. Tag the evidence immutably as `canonical-operational-recovery-drills-<revision>`.

## Phase 8 — final readiness audit

Verify no P0/P1/P2 operational blocker and all canonical, lifecycle, ownership, ExitQuote, Final30, API, provider, accounting, backup, release, evidence, history, supervised-burn-in, operational-drill, pytest, and reconciliation contracts. Publish `docs/PAPER_RUNTIME_READINESS_CERTIFICATE.md` with one verdict:

- `READY_FOR_SUPERVISED_AUTONOMOUS_PAPER_OPERATION`
- `READY_FOR_LIMITED_UNATTENDED_PAPER_PILOT`
- `BLOCKED`
- `INCONCLUSIVE`

Proceed to an unattended pilot only with `READY_FOR_LIMITED_UNATTENDED_PAPER_PILOT`.

## Phase 9 — limited unattended PAPER pilot

Require at least three successful sessions on distinct NSE dates with one digest, hard deadline, emergency stop, no routine intervention, clean daily reconciliation, and no fallback or state ambiguity. Tag as `limited-unattended-paper-pilot-verified-<revision>`. Any source change invalidates the count and returns to requalification.

## Phase 10 — final certification

Only after all evidence exists, create final digest, Git bundle, consistent canonical SQLite backup, activation/schema/generation manifest, reconciliation, full-test evidence, supervised and unattended evidence, recovery evidence, operator and rollback runbooks, and `docs/PAPER_RUNTIME_PRODUCTION_CERTIFICATE.md`.

Create `/root/nse-trading-engine-backups/nse-paper-production-grade-<UTC_TIMESTAMP>/`, excluding secrets. Commit as `Certify production grade NSE PAPER runtime`, create immutable tag `nse-paper-runtime-production-grade-<revision>`, set state `PROJECT_COMPLETE`, and report only then:

`PROJECT_COMPLETE_PAPER_ONLY`

After certification, offer only a simple PAPER workflow through canonical wrappers:

- `nse-paper-daily-start`
- `nse-paper-status`
- `nse-paper-emergency-stop`
- `nse-paper-daily-report`

Provider authentication may be refreshed automatically only through an existing supported secure mechanism. Interactive login or MFA sets `AUTH_REQUIRED`, names the exact official workflow, never fakes readiness, and prevents session start. Token presence is not provider-data readiness.

## Phase 11 — adversarial self-audit

Assume the project is not complete and try to prove the conclusion wrong. Search for races, stale paths, invalid assumptions, date/holiday rollover bugs, tmux/systemd edges, replay/live differences, auth expiry, provider outage, cache corruption, duplicate ownership, reboot, disk/memory/clock issues, interrupted reconciliation, orphan controllers, stale permits, wrong digest, partial writes, filesystem failures, and SQLite recovery edges. Repair, test, requalify, and repeat until no new P0/P1 issue remains.

## Failure and reporting policy

On command failure: identify and reproduce the exact cause, make the smallest correction, rerun focused/broad gates and only the required full suite, checkpoint, and continue. On session failure: never count it; preserve and classify evidence as provider, auth, runtime, readiness, lifecycle, canonical, or operator-gate failure; repair only outside active operation; requalify after runtime-source changes.

Keep visible output concise and detailed evidence external. Report major-stage verdict, HEAD/tag, digest, pytest, reconciliation, next state, and exact operator gate when one genuinely exists.

At the first market-evidence wait state, report engineering verdict, latest HEAD/tags, digest, full pytest, reconciliation, controller service/timer status, next valid trading date, auth and operator-presence requirements, status command, and emergency-stop command.

At final completion, report final HEAD/tag/digest/generation/test result, counted sessions, pilot sessions, reconciliation, backup and certificate, and explicitly confirm PAPER ONLY, permanently disabled real execution, no unresolved P0/P1/P2 operational blocker, and `PROJECT_COMPLETE_PAPER_ONLY`.
