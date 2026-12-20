# Paperclip PAPER Execution Null Adapter — CP16

**Status:** TEST_ONLY_PAPER_EXECUTION_ADAPTER_DESIGN_READY  
**Version:** CP16_PAPER_EXECUTION_ADAPTER_VERSION (see source)  
**Prerequisite:** CP15 Attached Bridge Context with `AUDIT_ATTACHED_DRY_RUN_CONTEXT_ONLY`

---

## 1. Purpose

CP16 defines a **test-only PAPER execution adapter boundary** using a **null
adapter** that can never submit or execute anything. It is a design checkpoint
between CP15 (Agent Bridge observes CP14 dry-run envelope) and the locked CP17
fixture-only execution rehearsal checkpoint.

CP16 does **not** implement CP17.  
CP16 does **not** place paper orders.  
CP16 does **not** place live orders.  
CP16 does **not** call `paper_broker`.  
CP16 does **not** call broker.  
CP16 does **not** call Dhan.  
CP16 does **not** create broker payloads.  
CP16 does **not** create executable order tickets.  
CP16 does **not** create executable quantity, price, or order type.  
CP16 does **not** mutate runtime config.  
CP16 does **not** wire active runtime session loop.  
CP16 does **not** change Agent Bridge.  
CP16 does **not** enable runtime authority.  
CP16 does **not** enable REQUIRED mode.  
CP16 does **not** block runtime entries.  
CP16 does **not** enable enforcement.  
CP16 does **not** automatically promote Paperclip.  
CP16 does **not** grant exit authority.  
CP16 does **not** grant halt authority.  
CP16 does **not** delete old Paperclip agents.  
CP17 is now locked as `paperclip-paper-execution-rehearsal-cp17-v1`; CP16
remains a null-adapter design boundary and does not implement any later
checkpoint.

---

## 2. Architecture

```
CP15 Bridge Context + Audit (cached artifact)
    |
    v
CP16 Adapter Policy (default DISABLED)
    |
    v
CP16 Adapter Contract Builder (revalidates CP15/CP14 chain)
    |
    v
CP16 Null Adapter (refuses execution by design)
    |
    v
CP16 Readiness Preview (display-only, non-executing)
    |
    v
CP16 Store (atomic sanitized artifacts)
```

### 2.1 CP16 Source Files

| File | Role |
|------|------|
| `app/paperclip_paper_execution_adapter_policy.py` | Policy settings, mode, dangerous flags |
| `app/paperclip_paper_execution_adapter_contract.py` | Contract dataclass, CP15/CP14 revalidation |
| `app/paperclip_paper_execution_null_adapter.py` | Null adapter that refuses execution by design |
| `app/paperclip_paper_execution_readiness_preview.py` | Display-only readiness preview |
| `app/paperclip_paper_execution_adapter_store.py` | Sanitizer, atomic read/write |
| `scripts/paperclip_paper_execution_adapter_check_once.py` | CLI entry with `--fixture` support |
| `docs/PAPERCLIP_PAPER_EXECUTION_ADAPTER_CP16.md` | This document |

---

## 3. Modes

| Mode | Enabled | Description |
|------|---------|-------------|
| `DISABLED` | `enabled=False` | All CP16 artifacts report NOOP status |
| `NULL_ADAPTER_TEST_ONLY` | `enabled=True` | Full null-adapter design evaluation (fixture-only) |

Only `NULL_ADAPTER_TEST_ONLY` and `DISABLED` are allowed. No `REQUIRED`,
`ENFORCED`, or `AUTOMATIC` modes exist.

---

## 4. Policy

`PaperclipPaperExecutionAdapterPolicy` defines:

- **enabled** (default `False`)
- **mode**: `DISABLED` | `NULL_ADAPTER_TEST_ONLY` (default `DISABLED`)
- **source**: fixture / cached_artifact / local_json
- **dry_run**: always `True`
- **fixture_only**: always `True` when NULL_ADAPTER_TEST_ONLY
- **null_adapter_only**: always `True` when NULL_ADAPTER_TEST_ONLY
- **can_submit_to_broker**: always `False`
- **can_execute_order**: always `False`
- **paper_execution_null_adapter_design_enabled**: `True` only when mode is
  `NULL_ADAPTER_TEST_ONLY`
- All dangerous/execution flags forced `False`

Invalid modes fall back to `DISABLED`.

### 4.1 Prerequisites

- CP15 bridge context must exist and be `AUDIT_ATTACHED_DRY_RUN_CONTEXT_ONLY`
- CP15 bridge audit must exist and be `AUDIT_ATTACHED_DRY_RUN_CONTEXT_ONLY`
- CP15 must have `audit_only=True`, `allowed_to_continue=True`
- CP15 must have `can_influence_order_decision=False`, `can_create_order=False`,
  `can_submit_order=False`, `can_call_paper_broker=False`, `can_call_broker=False`
- CP14 envelope must exist and be `DRY_RUN_ENVELOPE_READY_FOR_CP15_DESIGN_ONLY`
- CP13 veto binding must exist
- CP12 recommendation binding must exist
- All hash bindings must match
- No dangerous/execution flags
- No broker payload, order ticket, or executable fields
- Valid market, timeframe, product_scope, side

---

## 5. Contract

`PaperclipPaperExecutionAdapterContract` is created by `build_adapter_contract()`.

Status values:

| Status | Meaning |
|--------|---------|
| `DISABLED_NOOP` | Policy is disabled |
| `BLOCKED_INSUFFICIENT_PRECONDITIONS` | Missing CP15/CP14/CP13/CP12 bindings |
| `BLOCKED_INVALID_CP15_AUDIT` | CP15 not attached or audit_only=False |
| `BLOCKED_INVALID_CP14_CHAIN` | CP14 not in ready status |
| `BLOCKED_UNSAFE_EXECUTION_REQUEST` | Dangerous flags or forbidden structures |
| `NULL_ADAPTER_READY_FOR_CP17_FIXTURE_REHEARSAL_ONLY` | All checks pass |

Ready means CP17 fixture-only rehearsal eligibility only.  
It does **not** mean runtime-ready.  
It does **not** mean broker-ready.  
It does **not** mean order-ready.

---

## 6. Null Adapter

`PaperclipPaperExecutionNullAdapter` is created by `run_null_adapter()`.

- Adapter type is always `NULL_ADAPTER`
- Refuses execution by design
- Never calls `paper_broker`, broker, Dhan, or provider
- Never creates broker payload or order ticket
- Never mutates runtime config or wires session loop

Result values:

| Result | Meaning |
|--------|---------|
| `DISABLED_NOOP` | Policy is disabled |
| `REFUSED_EXECUTION_BY_DESIGN` | Valid contract, execution refused |
| `PREVIEW_CREATED_WITHOUT_EXECUTION` | Preview generated, no execution |
| `BLOCKED_UNSAFE_INPUT` | Invalid or dangerous input |

---

## 7. Readiness Preview

`PaperclipPaperExecutionReadinessPreview` is created by
`build_readiness_preview()`.

- Display-only, non-executing, non-submittable
- Contains advisory quantity/risk metadata only (clearly labeled advisory_only)
- Never contains broker payload, order ticket, executable quantity, price, or
  order type
- Not broker-usable

Status values:

| Status | Meaning |
|--------|---------|
| `NO_PREVIEW_DISABLED` | Policy is disabled |
| `PREVIEW_BLOCKED` | Contract or null adapter not ready |
| `PREVIEW_READY_FOR_CP17_FIXTURE_REHEARSAL_ONLY` | Ready for CP17 design |

---

## 8. CP12–CP16 Chain

```
CP12: Entry Recommendation (non-executing)
CP13: Python Entry Veto (accepts/rejects)
CP14: Dry-Run Envelope (inert, non-submittable)
CP15: Agent Bridge Audit Hook (default-disabled, observes CP14)
CP16: Null Adapter Design (defines future PAPER execution boundary)
CP17: Locked fixture-only execution rehearsal (paperclip-paper-execution-rehearsal-cp17-v1)
```

Every artifact in this chain is non-executing, non-submittable, and
fixture-only. No artifact can place an order, call broker, or mutate runtime.

---

## 9. Safety Boundaries

CP16 enforces the following invariants:

- All dangerous flags forced `False` in policy, contract, null adapter,
  readiness preview, and store sanitizer
- Sensitive keys (secret, token, nonce, credential, .env) stripped or redacted
- Forbidden structures (broker_payload, order_ticket, executable_*)
  stripped or blocked
- Missing/corrupt artifacts return `None` safely
- Write failures use atomic tempfile + replace; cannot enable authority
- Null adapter refuses execution by design
- No broker, Dhan, provider, or paper_broker imports in CP16 code
- No Agent Bridge modification
- No runtime config mutation
- No session loop wiring

---

## 10. Legacy 41

All legacy Paperclip UI agents (approximately 41) remain
`IGNORED_FOR_RUNTIME_AUTHORITY`. They are preserved for audit only and cannot
participate in CP16 adapter decisions.

---

## 11. Dashboard Interpretation

The CP16 dashboard section is display-only and reads cached artifacts only.
It does not query the database, mutate state, or claim authority.

Key fields:

- **Status**: READY_FOR_CP17_FIXTURE_REHEARSAL_ONLY / BLOCKED / DISABLED / NO_REPORT
- **Mode**: NULL_ADAPTER_TEST_ONLY / DISABLED
- **Can execute order**: FALSE
- **Can submit to broker**: FALSE
- All execution flags: DISABLED
- Ready means: CP17_FIXTURE_ONLY_REHEARSAL_DESIGN_ONLY

---

## 12. Next Checkpoint

CP17 is locked as `paperclip-paper-execution-rehearsal-cp17-v1`. CP16 remains
unchanged as a test-only null-adapter design boundary and does not imply or
require any CP18 implementation.

---

## 13. Rollback Plan

If CP16 artifacts must be removed:

1. Delete `data/paperclip_paper_execution_adapter/` directory
2. Delete CP16 source files from `app/`
3. Delete CP16 tests from `tests/`
4. Delete CP16 CLI from `scripts/`
5. Revert dashboard and CP15 doc changes
6. Remove CP16 section from docs

No runtime state, order history, or broker configuration is affected.
