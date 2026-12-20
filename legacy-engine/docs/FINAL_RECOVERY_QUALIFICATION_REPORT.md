# Final Failure and Recovery Qualification Report

Verdict: **FAILURE_RECOVERY_QUALIFICATION_PASS_TEST_VERIFIED_ONLY**

This report qualifies isolated recovery behavior for the current runtime
source. It is not a real-market session, supervised burn-in session,
operational production-recovery event, or unattended pilot session.

## Qualified source

- Commit: `ff17da748e434878161b34f0a9a992a87150ad3a`
- Latest evidence tag: `final-offline-market-replay-verified-v1`
- Runtime-source digest:
  `ef0181504b317662ded33845e820e57fc042e984f616cec43e5c44479ac891cd`
- Canonical reconciliation after qualification: `READY_CANONICAL_ACTIVE`
- SQLite integrity: `ok`
- Projection and operation-identity health: `OK`
- Orders / OPEN / EXIT_PENDING: `0 / 0 / 0`

## Core recovery matrix

The serial temporary-state matrix mapped 30 recovery cases to 29 unique exact
pytest nodes. Result: **29 passed in 26.41s**, exit code 0.

| Recovery contract | Result |
| --- | --- |
| Crash before canonical commit | PASS |
| Crash after commit and idempotent replay | PASS |
| Duplicate entry and exit operation | PASS |
| Projection divergence fails closed | PASS |
| SQLite WAL-consistent backup and recovery | PASS |
| Stale PID and PID-reuse identity rejection | PASS |
| Failed lifecycle start compensation | PASS |
| Stale monitor lease / generation / PID reuse | PASS |
| Stale approval-generation binding | PASS |
| API worker timeout, circuit, cooperative shutdown | PASS |
| Provider cooldown and empty data | PASS |
| Dhan unavailable with valid Zerodha event evidence | PASS |
| Both providers unavailable | PASS |
| Expired, consumed, wrong-date, wrong-digest, and concurrent permit | PASS |
| Interrupted/repeated reconciliation determinism | PASS |
| Backup restore only to an empty temporary root | PASS |
| Active projection recovery and missing-database no-fallback | PASS |
| History compaction lock ownership | PASS |
| `EXIT_PENDING` restart recovery | PASS |
| Interrupted schema bootstrap restart | PASS |

The exact scenario-to-node map is stored in the restricted external campaign
report `final-recovery-core-matrix.json`.

## Durable-controller recovery qualification

The external `nse-paper-completiond` package was exercised only in no-launch
mode. Its deterministic self-test ran twice with the same 31/31 checks passing.
The checks cover:

- atomic state transitions and restrictive permissions;
- false-booleans and readiness key names never producing a false green;
- strict semantic provider/Final30 success values;
- auth, no-data, disagreement, stale Final30, digest, canonical,
  reconciliation, duplicate-process, consumed-permit, and cutoff blockers;
- disk warning and critical classification;
- third-attempt bounded recovery and fourth-attempt rejection;
- no relaunch after permit consumption;
- interrupted post-session reconciliation with a bounded second attempt;
- secret-key redaction;
- zero provider, runtime, order, tmux, and systemd actions.

The exact bootstrap script was also run directly in no-launch mode. It wrote
non-secret bootstrap metadata before Python import and transitioned durably to
`WAITING_FOR_PREOPEN` without a runtime or permit. Controlled failure fixtures
proved that missing Python, missing working directory, immediate Python parse
failure, and log-directory creation failure return nonzero and preserve
evidence. A separate stdlib-only state writer records `CONTROLLER_BOOTSTRAP_FAILED`
even when the main controller cannot import.

Static systemd verification passed. The timer calendar resolves to 08:30 IST
(03:00 UTC) on the next weekday, uses `Persistent=true`, and delegates to a
launcher that requires tmux/process/log/state handshake. The tmux controller
uses a dedicated socket, enables `remain-on-exit`, captures failed pane output,
and allows at most three pre-permit relaunches.

Because `AGENTS.md` prohibits Codex from starting or killing tmux and from
installing market-runtime scheduling, no real tmux or systemd child-death drill
was performed. That case is qualified as **synthetic no-launch fault
injection**, not operational evidence. Installation and operational startup
remain an explicit operator gate after source freeze and date-specific auth.

## Protected-state proof

Production `data/**`, production logs, and `.env` metadata were unchanged
across both the core matrix and controller fault injection. `.env` content was
not read. No provider call, runtime start, permit creation/consumption, paper
order, or live-order call occurred.

## Limitation

All results in this report are `TEST_VERIFIED_ONLY`. Operational recovery drills
required after five counted supervised sessions remain separately required and
must use real, flat, operator-authorized PAPER runtime evidence.
