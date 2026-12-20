# Paperclip Python Entry Veto Gate — CP13

## Purpose

CP13 implements a **Python veto artifact gate** for the Paperclip entry
recommendation pipeline. It consumes CP12 recommendation evidence and produces
a veto-only artifact that marks CP14 dry-run-envelope eligibility.

## Scope

- **Mode:** `VETO_ONLY` or `DISABLED`
- **Statuses:** `ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY`, `REJECTED_BY_PYTHON_VETO`,
  `BLOCKED_BY_*`, `INSUFFICIENT_PRECONDITIONS`, `DISABLED_NOOP`
- **No execution authority:** ACCEPT means CP14 dry-run-envelope eligibility only
- **No broker payload:** Never creates order tickets or broker payloads
- **No broker/Dhan calls:** Never calls broker or Dhan APIs
- **No REQUIRED mode:** CP13 does not support REQUIRED, blocking, or enforcement
- **No runtime mutation:** Never mutates runtime config or wires session loops
- **No Agent Bridge change:** Never modifies Agent Bridge
- **No broker path change:** Never modifies broker paths
- **No exit/halt authority:** Never grants exit or halt authority

## Evidence Input

CP13 expects the following CP12 artifacts:

1. **CP12 recommendation** - Must have `status=RECOMMENDATION_READY_FOR_PYTHON_VETO`
   and `python_veto_required=True`
2. **CP12 contract** - Must have `scope=PAPER_ENTRY_RECOMMENDATION_ONLY`
3. **CP12 package** - Must contain both recommendation and contract

All three artifacts undergo sanitization and dangerous-flag scanning.

## Precondition Validation

- Missing CP12 recommendation → `INSUFFICIENT_PRECONDITIONS`
- Missing CP12 contract → `INSUFFICIENT_PRECONDITIONS`
- Missing CP12 package → `INSUFFICIENT_PRECONDITIONS`
- Malformed CP12 artifact → `BLOCKED_BY_INVALID_EVIDENCE`
- CP12 not ready → `BLOCKED_BY_CP12`
- CP12 missing python veto marker → `BLOCKED_BY_CP12`
- CP12 safety blocked → `BLOCKED_BY_SAFETY`
- CP12 unsafe flags → `BLOCKED_BY_SAFETY`
- Missing Final30 → `BLOCKED_BY_FINAL30`
- Symbol not in Final30 → `BLOCKED_BY_FINAL30`
- Final30 hash mismatch → `BLOCKED_BY_FINAL30`
- Missing fact packet hash → `BLOCKED_BY_FACT_PACKET`
- Fact hash mismatch → `BLOCKED_BY_FACT_PACKET`
- Missing session id → blocked (through fact packet or Final30)
- Missing signed verdict → `BLOCKED_BY_SIGNED_VERDICT`
- Signed verdict mismatch → `BLOCKED_BY_SIGNED_VERDICT`

## Accept → Meaning

`ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY` means:

- The CP12 recommendation is valid
- Preconditions are met
- The Python veto gate has validated the evidence
- The entry is **eligible** for CP14 dry-run envelope processing
- **No order execution occurs**
- **No broker payload is created**
- **No paper order is placed**
- **No live order is placed**
- **No broker call is made**
- **No Dhan call is made**
- CP14 will define the actual dry-run envelope behavior

## Rejection

`REJECTED_BY_PYTHON_VETO` means the Python veto gate explicitly rejected the
entry recommendation. This can happen through:

- `--force-python-reject` flag
- Future automated safety checks

## Dangerous Flags

All dangerous flags are forced to `False` by:

1. `__post_init__` in `PaperclipEntryVeto`
2. `_force_safety_flags` method
3. `to_dict` serialization
4. `sanitize_veto_artifact` in store

## Sanitization

The veto store recursively:

- Removes keys matching secret patterns (`.env`, `token`, `secret`, etc.)
- Forces all dangerous flags to `False`
- Redacts string values matching secret patterns

## Next: CP14 Dry-Run Envelope

When a CP13 veto produces `ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY`, the
**CP14 PAPER Order Dry-Run Envelope** can consume it to build a non-executing,
non-submittable envelope artifact. See:

- [CP14 Documentation](./PAPERCLIP_ORDER_DRY_RUN_ENVELOPE_CP14.md)
- `app/paperclip_order_dry_run_envelope.py`
- `tests/test_paperclip_order_dry_run_*.py`

## Files

```
app/paperclip_entry_veto_gate.py
app/paperclip_entry_veto_contract.py
app/paperclip_entry_veto_validator.py
app/paperclip_entry_veto_store.py
scripts/paperclip_entry_veto_check_once.py
docs/PAPERCLIP_ENTRY_VETO_GATE_CP13.md
tests/test_paperclip_entry_veto_gate.py
tests/test_paperclip_entry_veto_contract.py
tests/test_paperclip_entry_veto_validator.py
tests/test_paperclip_entry_veto_store.py
tests/test_paperclip_entry_veto_cli.py
tests/test_paperclip_entry_veto_integration.py
tests/test_paperclip_entry_veto_no_execution.py
tests/test_paperclip_entry_veto_adversarial.py
```

## Safety

CP13 does NOT:

- Read `.env`
- Print credentials
- Call Dhan
- Call broker
- Place paper orders
- Place live orders
- Enable runtime authority
- Enable REQUIRED mode
- Enable blocking
- Enable enforcement
- Enable automatic promotion
- Mutate runtime config
- Wire session loops
- Modify Agent Bridge
- Modify broker paths
- Grant exit authority
- Grant halt authority
- Start or stop runtime sessions
- Query or mutate Paperclip DB
- Stage or commit data artifacts
