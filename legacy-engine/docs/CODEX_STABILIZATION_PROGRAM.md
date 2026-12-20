# NSE PAPER Production Readiness Program

Program ID: `NSE_PAPER_PRODUCTION_READINESS`  
Program version: `3.0`

This document is the static definition of the PAPER production-readiness
program. Live sub-step state is stored outside Git in the restricted
orchestrator checkpoint at
`/root/nse-trading-engine-backups/stabilization-orchestrator/state.json`.

## Mission and safety boundary

The program stabilizes, validates, and qualifies the NSE engine for supervised
and, only after separate evidence and authorization, limited unattended PAPER
operation. It never enables live trading, calls a real broker order path, or
uses JSON as a fallback for canonical execution state.

Core rules:

- PAPER mode is mandatory and real broker execution remains disabled.
- `.env`, credentials, provider tokens, and browser-auth state are never read,
  copied, printed, or committed by the orchestrator.
- Production `data/**` is never staged in Git.
- Offline phases do not call providers and leave production state unchanged.
- A phase or market session is resumed from the external checkpoint and Git
  evidence; completed work is not repeated without invalidation evidence.
- At most one major phase, or one authorized market session, runs per
  invocation.
- Runtime-source changes after source freeze invalidate affected operational
  evidence.
- Immutable tags identify completed milestones; existing tags are never moved.

## Program phases

1. Canonical-active readiness hardening: typed diagnostics, fail-closed status,
   reconciliation, and a verified post-activation baseline backup.
2. Offline failure, recovery, WAL, idempotency, and backup-restore drills using
   isolated state only.
3. Operator-authorized bounded startup smoke with providers, approval, orders,
   and trading blocked.
4. Reproducible performance characterization and bounded hardening.
5. Burn-in preparation, operator runbooks, controller validation, and runtime
   source freeze.
6. At least five separately authorized supervised PAPER market sessions on one
   frozen runtime source, including natural no-trade and complete natural trade
   lifecycle evidence.
7. Controlled recovery drills on the qualified build; production flat-runtime
   drills require separate authorization.
8. Final supervised-readiness audit and certificate.
9. Optional limited unattended PAPER pilot, requiring an explicit operator
   decision and per-session authorization.
10. Final PAPER-only project certification and durable rollback package.

## Completion states

- `STABILIZATION_COMPLETE`: certified for supervised autonomous PAPER operation.
- `LIMITED_UNATTENDED_PILOT_COMPLETE`: the separately authorized pilot passed.
- `PROJECT_COMPLETE`: final PAPER certificate, backup, documentation, and audit
  passed.

Waiting, blocked, and inconclusive states are evidence-bearing outcomes and are
never converted into completion merely because commands were attempted.

## Authorization gates

Startup smoke, each supervised session, production recovery drills, and each
unattended pilot session require the exact authorization text defined in the
program prompt and recorded in the external checkpoint. Preparing a gate does
not authorize crossing it.

## Evidence hierarchy

Conflicts are resolved in this order: immutable Git evidence, current source
and schema contracts, canonical SQLite marker/database, fresh reconciliation,
external checkpoint, tracked handoff documents, then historical assistant
output.

