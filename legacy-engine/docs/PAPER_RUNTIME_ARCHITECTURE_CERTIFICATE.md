# NSE PAPER Runtime Architecture Certificate

Verdict: `ARCHITECTURE_COMPLETE_PENDING_OPERATIONAL_VALIDATION`

Architecture release tag: `nse-paper-architecture-complete-v4`

Runtime-source digest: `106799c75592c8c72a36dfd15764b30cebacedfe05c089f25d71ca36a1a6adb8`

This certificate covers architecture and deterministic no-launch validation. It is not a production-readiness certificate and does not claim real-market, supervised, recovery-operation, or unattended-pilot evidence.

## Implemented architecture

- Phase 6: source-freeze validation, exact-date calendar and supervision records, provider/auth/readiness evidence, unique atomic permits, canonical lifecycle delegation, bounded deadline runners, evidence collection, counted/uncounted classification, post-session reconciliation, and supervised/automated-observation workflows.
- Phase 7: a declarative recovery catalog, temporary-only test drill runner, operational evidence ingestion, strict provenance binding, cleanup/reconciliation requirements, and recovery status/report commands.
- Phase 8: an evidence-derived readiness manifest, claim-level classifications, semantic evidence checks, strict supervised/recovery minimums, verdict engine, and certificate renderer.
- Phase 9: readiness-gated pilot preparation, explicit authorization, same-day source-bound permits, safe-start/deadline checks, canonical lifecycle start, intervention evidence, three-date counter, source invalidation, and supervised fallback.
- Phase 10: final evidence derivation, production admission, certificate generation, consistent backup orchestration, final manifest verification, interrupted release recovery, immutable tag allocation, and `PROJECT_COMPLETE_PAPER_ONLY` only after every prerequisite verifies.
- Daily operation: one canonical command family for private-auth metadata, readiness, supervised start, status, emergency stop, reconciliation, and reporting. No live-trading option exists.
- Durable orchestration: `nse-paper-completiond` and `validationd` service/timer packages use absolute paths, restrictive permissions, atomic state, pre-import bootstrap logging, bounded relaunch, process identity, no-launch validation, and fail-closed evidence transitions.
- Deferred validation is bound to one exact architecture HEAD, runtime digest, complete tracked qualification-tree digest, and clean non-production workspace for the whole queue. Any source, test, configuration, or documentation change between jobs invalidates the queue before another command can run. Queue replacement holds the same exclusive lock, archives prior terminal evidence, and clears the systemd terminal marker only after the replacement queue is durable. Immutable tags v1–v3 retain the earlier architecture states; v4 contains the complete validation-input and terminal-recovery contract.

## Closeout repairs

- Provider diagnostics remain read-only unless explicit execution is selected; provider telemetry is non-economic and cannot write canonical execution projections.
- Natural entry and normal target/stop exit evidence is distinguished from EOD closure before a supervised campaign can qualify.
- EOD date filtering parses position timestamps into IST instead of comparing raw UTC prefixes, and missing/invalid position date evidence requires review rather than an invented date.
- Daily auth metadata validation is reachable, exact-schema, source-bound, date-bound, non-secret, and never treated as live provider readiness.
- Source-freeze and production-release workflows recover safely from one-sided tag or interrupted evidence publication without moving immutable tags.
- Backup, evidence, and certificate paths reject symlinks and paths outside approved roots.

## Validation completed for this architecture

- Architecture regression suite: 77 passed.
- PAPER session-loop suite: 35 passed, 15 warnings.
- Provider/readiness matrix: 182 passed.
- Lifecycle/monitor/burn-in matrix: 156 passed.
- Final source-safety A-D matrix: 88 passed after the exact containment repair.
- Canonical/recovery/accounting matrix: 138 passed.
- Final30/router/fallback matrix: 180 passed.
- API/canonical/EOD/lifecycle matrix: 131 passed after the IST rollover repair.
- Python compile, shell syntax, external Python compile, Git diff check, and systemd unit verification: passed.
- Completiond deterministic self-test: 48/48 checks passed with zero provider, runtime, order, tmux, or systemd action and an unconsumed permit.
- Completiond bootstrap no-launch probe and validationd self-test/no-execute plan: passed.

The first architecture-current full serial suite produced `7494 passed, 2 failed, 167 warnings`; both failures were stale UTC-date test fixtures contradicting the repaired IST EOD contract. The exact regressions and a 165-test corrective matrix pass. Validation-input and terminal-recovery repairs change runtime source and invalidate candidate r6 as well as that failed queue. A fresh full serial suite and reconciliation are queued for v4; the next candidate must not be created until both pass.

## Evidence still required

- final current-source serial pytest and source-safety evidence;
- current-source offline replay and test recovery qualification;
- fresh canonical reconciliation and next source freeze;
- operator-executed startup smoke if repository policy still requires it;
- live Dhan and Zerodha readiness plus current Final30 evidence;
- five counted supervised PAPER sessions on distinct NSE dates, including natural no-trade, entry, and exit coverage;
- operational recovery-drill evidence;
- an evidence-derived readiness verdict permitting a limited unattended pilot;
- three counted limited-unattended PAPER sessions on distinct dates;
- final backup, manifest, production certificate, commit, and immutable production tag.

No replay or simulation is classified as operational evidence. No failed or all-`NO_DATA` session is counted.

## Next operator-independent validation

The durable queue is `/root/nse-trading-engine-backups/final-autonomous-completion/deferred-validation-queue.json`. Its market-independent stages are source safety, the full serial suite, offline replay, test-only recovery qualification, fresh reconciliation, and the next candidate source freeze. The service/timer package is prepared but is not installed or started by this architecture closeout.

## Daily workflow after current-source freeze

```text
nse-paper-daily-auth-prepare
nse-paper-daily-auth-status
nse-paper-daily-readiness
nse-paper-daily-start
nse-paper-status
nse-paper-emergency-stop
nse-paper-daily-report
nse-paper-reconcile
```

PAPER ONLY. Real broker execution remains permanently disabled.
