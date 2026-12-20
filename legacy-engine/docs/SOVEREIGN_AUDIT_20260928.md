# Production-shaped adversarial audit: 2026-09-28

This document records scope and reproducible fixes, not a READY certificate.
The final exact-HEAD regression log and production admission evidence are
separate operational artifacts. No live-provider or human evidence is inferred
from tests. No production session, provider call, or order was initiated.

## Baseline and compatibility

- Production baseline: `f6465efce2aa66bef0f4e17cbce5d660fbff76f5`.
- Complete isolated worktree; all 999 baseline tracked files present; no sparse
  checkout. Production tracked source was clean; dirty runtime files preserved.
- Python 3.12.3; dependency check passed. Disk/inode availability was measured,
  not inferred from tests. Host process inspection must run outside a sandbox PID
  namespace; a sandbox-only `ps` is not proof of production quiescence.
- Execution and candle SQLite integrity checks returned `ok`.
- Current execution revision is integer 1; activation generation
  `f17a76ff32da07ca5bd628e0`; manifest
  `MIGRATION:67829f5decef21ce2c52e9a0`. Economic tables are empty.
- Ten critical runtime JSON contracts validate without blocking format errors.
  The neutral undated daily projection and September 18 Final30 are historical
  diagnostics, not current-session readiness. Provider/plane snapshots are also
  historical and cannot prove adoption or liveness.
- The existing source-freeze record is stale. Refresh only through the supported
  `source-freeze-next` authority after exact-HEAD safe regression and fresh
  reconciliation. This also rebinds completiond's configuration/package digest
  and leaves it disarmed. A source checkout alone cannot repair this contract.
- Completiond executables live outside Git. Its package must be checked
  separately; repository tests do not certify an arbitrary external package.
- NSE calendar checked against circular CMTR71775 (12 December 2025):
  https://nsearchives.nseindia.com/content/circulars/CMTR71775.pdf . September 29,
  2026 is the next ordinary session after September 28. Special-session hours
  require separate exchange evidence; the ordinary calendar does not authorize
  Muhurat trading.

## Reproduced defects and root-cause corrections

| Finding | Severity | Correction / regression |
|---|---|---|
| Cold WAL legacy revision repair rejects its own SQLite sidecar creation | P1 | Fence stable main/JSON artifacts plus logical economic fingerprint under the SQLite writer lock; cold-WAL and concurrent-commit tests |
| Maintenance scanner ignores other recovery commands and runtime arguments containing `codex` | P1 | Exclude actual self/ancestor PIDs; executable-specific editor exclusions; scope generic matches by repository ownership |
| Malformed, empty, absent-segment or wrong-year holiday data can open a weekday | P1 | Require valid nonempty requested-segment/current-year coverage; unknown calendar blocks |
| READY and final admission need not require completed strategy bars | P2 | Explicit eligibility in readiness, evidence validation and action-time recheck; old evidence without the field must be regenerated |
| Boolean/string/float canonical revisions can be accepted/coerced | P1 | Strict integer revision validation; invalid stored revision remains blocked, never silently repaired |
| FIFO evidence can block before regular-file validation | P1 | Nonblocking open followed by descriptor type/size validation for campaign and read-only domain evidence |
| Provider hysteresis accumulates interrupted observations and shares time across symbols | P2 | Per-symbol continuous failure/recovery windows; reset on interruption and switch |
| Dhan mapping chooses one of equally ranked conflicting IDs; non-equity rows remain selectable | P2 | Reject ambiguity and non-equity mappings in index and fallback paths; old indexes rebuild idempotently using schema version 2 |
| Runbook combines a resident legacy supervisor with completiond's conflicting-owner gate | P1 | Document the existing data-only plane and bounded Final30 preparation authorities; do not arm competing PAPER launchers |
| Production source-freeze no longer binds current code | P1 operational | Supported re-freeze is required after release validation; not a manual JSON edit |

Tests: `test_sovereign_admission.py`, `test_sovereign_maintenance.py`,
`test_sovereign_provider_hysteresis.py`, `test_sovereign_instruments.py`.
Happy readiness fixtures explicitly supply strategy eligibility; assertions are
not removed or weakened. The cold-WAL fixture explicitly closes SQLite
connections, unlike a context manager that merely commits.

## Persisted contract rules

| Contract | Legacy / missing / stale behavior | Recovery authority |
|---|---|---|
| Execution schema / activation / manifest | Unknown schema or identity mismatch blocks; no JSON fallback for active canonical store | Canonical migration/activation CLI; verified backup first |
| Canonical revision | Missing active revision blocks; valid existing value idempotent; corrupt value rejected | Explicit `--repair-missing-revision`, bootstrap integer 1 only |
| Economic projections | SQLite authoritative; journal/projector identity checked; old cache cannot replace DB | Canonical projector/reconciliation |
| Worker authority columns | `start_token` and event `worker_generation` added idempotently; generation 0 is historical | Canonical market-data store initialization |
| Instrument index | Missing schema version cannot preserve old ambiguity semantics | Version-2 index rebuild from master; no provider call required for rebuild |
| Source freeze / completiond binding | Changed runtime digest invalidates admission | Exact-HEAD evidence import then `source-freeze-next` |
| Reconciliation | Date, source digest, activation/manifest/revision and age bound | Re-run supported reconciliation; never edit evidence |
| Readiness | Missing strategy eligibility fails closed; stale/consumed proof rejected | Current-session readiness aggregation |
| Final30 / candles / provider evidence | Previous date is not eligibility; current generation, events and completed bars required | Domain-owned producers, after valid authentication |
| Runtime PID / leases / stop fences | Process start identity, generation and heartbeat checked; PID existence alone insufficient | Canonical lifecycle/worker authorities |
| Auth declarations / supervision / permits | Date/digest/controller bound; declarations do not prove connectivity | Private auth plus real runtime adoption; genuine human confirmation |
| Temp JSON remnants | Readers use canonical names, not `.tmp`; atomic replacement/fsync protects final path | Preserve for diagnosis; no arbitrary cleanup |

The master CSV in the full checkout is byte-identical to the production CSV.
It is dated July 30; its presence is not proof that September instrument listings
are current. Provider master refresh and current-session mapping remain explicit
pre-market requirements. No credentials were inspected to resolve that boundary.

## Startup dependency graph

```text
validated release + supported source freeze + valid NSE date
  -> private provider authentication -> date/digest-bound auth metadata
  -> instrument refresh / current-date canonical identity registry
  -> reserved single data worker -> current stored-token adoption
  -> subscriptions -> reader -> bounded queue -> writer -> canonical events
  -> current-session completed candles + bounded Final30 producer
  -> exact current execution identity -> fresh reconciliation
  -> read-only daily readiness (including strategy eligibility)
  -> genuine presence + emergency-stop confirmations
  -> action-time identity/plane/domain rechecks
  -> completiond permit/deadline -> canonical lifecycle lease -> PAPER loop
  -> per-entry safety/risk recheck -> SQLite atomic economic transition
  -> protection / persisted exit intents -> EOD stop -> reconciliation
```

Do not combine this path with `nse-start`, legacy auto-approval, or a second
market-open supervisor. Cold boot does not manufacture auth, human presence,
subscriptions or bars. A mid-session restart must preserve position protection
and use the existing lifecycle authority; it is not a clean-start shortcut.

## Safety and validation boundaries

Tests run in the full isolated checkout with network disabled, private PID
namespace, production economic directory and campaign root masked, and `.env`
masked. Only the established eleven unsafe modules are excluded from the final
safe regression, never additional failing tests. Faults target temporary fixtures.

The supported active-baseline backup and isolated restore were exercised:
`/root/nse-trading-engine-backups/sovereign-audit-20260928/canonical-active-baseline-20260928T164804Z`.
The production DB was not overwritten. `/tmp` recovery backups alone are not
durable rollback protection.

Required live evidence remains: authentication acceptance, current token adoption,
fresh subscriptions/events, completed strategy candles, current Final30 and final
readiness. Required human evidence remains: actual operator presence and tested
emergency-stop readiness. None is asserted tonight.
