# CP11 — Paperclip PAPER Execution Design Gate

## Purpose

CP11 is a controlled **design gate / authority constitution / future activation contract** for Paperclip-controlled PAPER-only execution.

CP11 exists because CP10 (human review promotion gate) provides the human-approval wrapper for promotion readiness, but no explicit **constitution** has defined what Paperclip execution authority would look like, what safety kernels must remain non-bypassable, what limits must exist, what tests must pass, or what rollback plan must be in place before any future CP12 may grant limited execution authority.

## Why CP11 Exists After CP10

CP10 enables human review of CP8+CP9 evidence and produces a "next-checkpoint-only" approval.

CP11 uses that approval as one precondition and defines the **remaining preconditions, contracts, safety kernels, and limits** that must be satisfied before CP12 design can begin.

CP11 does **not** activate or implement CP12.

## What "Execution Design Gate" Means

The execution design gate is a **display-only governance layer** that:

- Reads CP10 review artifacts as input evidence
- Defines a future authority contract (what Paperclip may propose in CP12)
- Defines a non-bypassable safety contract (what Python safety kernels must remain in control)
- Produces a design decision (ready for human review, blocked, insufficient preconditions, etc.)
- Supports simulated human approval for "CP12 design only" (not execution authority)

**Design-ready is NOT execution-ready.** A DESIGN_READY status means only that preconditions for *designing CP12* are met, not that execution can begin.

## Authority Contract

The `PaperclipExecutionAuthorityContract` defines:

- **Scope**: `PAPER_ONLY_DESIGN`
- **Allowed future authority**: `PAPER_ENTRY_RECOMMENDATION`, `PAPER_ENTRY_AUTHORITY_CANDIDATE_FOR_CP12`
- **Explicitly disallowed now**: LIVE_TRADING, REAL_BROKER_ORDER, PRODUCTION_REQUIRED, BLOCKING, EXIT_AUTHORITY, HALT_AUTHORITY, RUNTIME_CONFIG_MUTATION, SESSION_LOOP_WIRING
- **Required preconditions for CP12**: CP1-CP10 locked, CP11 locked, human review artifact exists, safety contract accepted, dry-run proof passed, rollback plan accepted, operator approval for CP12 design only
- **Limits for CP12**: PAPER only, Final30 only, bounded position count/risk, non-bypassable kill switch, non-bypassable broker adapter, Python safety kernel final authority

This contract is **design metadata only**. It must not be imported by any runtime execution path as an activation config.

## Safety Contract

The `PaperclipExecutionSafetyContract` defines 14 non-bypassable kernels:

- PAPER/live flag guard
- Credential secrecy guard
- Final30 hard guard
- Exchange calendar guard
- Provider/data freshness guard
- Fact packet integrity guard
- Candidate/verdict/fact/session binding guard
- Risk ceilings
- Paper broker journal/lock
- Position manager hard SL/target/EOD
- Kill-switch canonical state
- Startup control plane
- State corruption guard
- Runtime contradiction blocker

**Bypass policy**: `NEVER_BYPASS`

**Paperclip limits**:
- Paperclip cannot bypass Python safety kernels
- Paperclip cannot access credentials
- Paperclip cannot call broker directly
- Paperclip cannot mutate runtime config
- Paperclip cannot enable live trading
- Paperclip cannot trade outside Final30
- Paperclip cannot bypass kill switch
- Paperclip cannot bypass risk limits

## CP10 Evidence Input

CP11 consumes CP10 review artifacts from `data/paperclip_human_review/`:

- `latest_human_review_decision.json`
- `latest_promotion_dossier.json`

Behavior:

- Missing CP10 decision => `INSUFFICIENT_PRECONDITIONS`
- Missing CP10 dossier => `INSUFFICIENT_PRECONDITIONS`
- Malformed CP10 artifact => `INSUFFICIENT_PRECONDITIONS` or `BLOCKED_BY_INVALID_EVIDENCE`
- CP10 not ready => `INSUFFICIENT_PRECONDITIONS`
- CP10 safety blocked => `BLOCKED_BY_SAFETY`
- CP10 unsafe authority flags => `BLOCKED_BY_SAFETY`
- CP10 runtime config mutation flag => `BLOCKED_BY_SAFETY`
- CP10 session wiring flag => `BLOCKED_BY_SAFETY`
- Clean CP10 next-checkpoint approval => `DESIGN_READY_FOR_HUMAN_REVIEW`

## Artifact Behavior

CP11 artifacts are stored in `data/paperclip_execution_design/`:

- `latest_execution_design_decision.json`
- `latest_execution_authority_contract.json`
- `latest_execution_safety_contract.json`
- `latest_execution_design_evidence.json`

Artifacts are:

- Written atomically (temp file + rename)
- Sanitized (no credentials, no nonces, no signatures, no tokens)
- Force-falsed for all authority/execution flags
- Read as `None` on missing or corrupt files

## Human Approval

Human approval in CP11 means only:

> Approved to design CP12.
> Not approved to execute.
> Not approved to enable REQUIRED.
> Not approved to block entries.
> Not approved to mutate runtime config.
> Not approved to wire session loop.
> Not approved to grant Paperclip order/exit/halt power.

Approval status values:

- `HUMAN_APPROVED_FOR_CP12_DESIGN_ONLY`
- `HUMAN_REJECTED`
- `DESIGN_READY_FOR_HUMAN_REVIEW` (awaiting approval)

## Dashboard Interpretation

The CP11 dashboard section shows:

- Status: DESIGN_READY / INSUFFICIENT_PRECONDITIONS / BLOCKED_BY_SAFETY / NO_REPORT
- Mode: DESIGN_ONLY / DISABLED
- Runtime authority: DISABLED_BY_DEFAULT
- PAPER execution: NOT_ENABLED_IN_CP11
- Production REQUIRED mode: NOT_AVAILABLE_IN_CP11
- Blocking: DISABLED
- Enforcement: DISABLED
- Automatic promotion: DISABLED
- Runtime config mutation: DISABLED
- Session loop wiring: DISABLED
- Agent Bridge change: DISABLED
- Broker path change: DISABLED
- Human approval: CP12_DESIGN_ONLY / NOT_APPROVED / REJECTED / NOT_APPLICABLE
- Legacy 41: IGNORED_FOR_RUNTIME_AUTHORITY

## Rollback Plan

Since CP11 changes no runtime behavior, rollback is trivial:

1. Remove `data/paperclip_execution_design/` artifacts (not staged)
2. Remove CP11 source files from commit
3. Revert dashboard changes

No config rollback, no session restart, no data migration needed.

## Safety Boundaries

CP11 does NOT:

- Enable runtime authority
- Enable PAPER execution
- Enable REQUIRED mode
- Block entries
- Enable enforcement
- Automatically promote Paperclip
- Mutate runtime config
- Wire active runtime session loop
- Modify agent_bridge
- Modify broker/risk/position-manager
- Place orders
- Call Dhan or provider APIs
- Delete old Paperclip agents

## Legacy 41 Isolation

Legacy 41 Paperclip UI agents remain:

- `IGNORED_FOR_RUNTIME_AUTHORITY` in all CP11 artifacts
- Unable to vote in CP2 shadow council
- Preserved for audit only

## Next Checkpoint (CP12)

CP12 may be designed only when CP11 produces `HUMAN_APPROVED_FOR_CP12_DESIGN_ONLY`.

CP12 scope (not implemented here):

- Controlled PAPER entry recommendation/authority
- Final30-bound execution
- Non-bypassable safety kernel enforcement
- Kill-switch integration
- Bounded risk/position limits
- Human approval for PAPER-only execution

## Safety Tags (CLI Output)

```
CP11_PAPER_EXECUTION_DESIGN_GATE
DESIGN_ONLY
AUTHORITY_CONTRACT_ONLY
SAFETY_CONTRACT_ONLY
NO_RUNTIME_AUTHORITY
NO_PAPER_EXECUTION_ENABLED
NO_REQUIRED_MODE
NO_BLOCKING
NO_ENFORCEMENT
NO_AUTOMATIC_PROMOTION
NO_RUNTIME_CONFIG_MUTATION
NO_SESSION_LOOP_WIRING
NO_AGENT_BRIDGE_CHANGE
NO_BROKER_PATH_CHANGE
NO_ORDER_EXECUTION
NO_EXIT_EXECUTION
NO_HALT_EXECUTION
NO_DHAN_CALLS
NO_PAPERCLIP_DB_MUTATION
LEGACY_41_IGNORED_FOR_AUTHORITY
```
