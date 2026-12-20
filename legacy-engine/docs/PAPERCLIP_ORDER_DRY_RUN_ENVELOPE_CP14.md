# Paperclip PAPER Order Dry-Run Envelope — CP14

**Status:** DRAFT (design-only, non-executing, non-submittable)  
**Version:** CP14_ORDER_DRY_RUN_VERSION (see source)  
**Prerequisite:** CP13 Accepted Veto (status `ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY`)

---

## 1. Purpose

CP14 wraps a CP13-accepted entry-veto into an inert dry-run envelope that is:

- **Non-executing** — never calls paper_broker, broker, or Dhan.
- **Non-submittable** — never creates a broker payload or order ticket.
- **Design-only** — ready for CP15 bridge design, not for production use.

The envelope is a read-only, display-only, audit-only artifact. It enforces
eighteen safety blocks via explicit guard checks and forces every dangerous flag
to `False` during serialization.

---

## 2. Architecture

```
CP13 Veto (ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY)
    |
    v
PaperclipOrderDryRunEvidence.from_fixture()    <-- test/CLI entry
    |
    v
run_dry_run_envelope()
    |-- _check_prerequisites(evidence, settings)   --> blocker_codes
    |-- _check_guards(evidence)                    --> blocker_codes
    |-- _build_envelope()                          --> PaperclipOrderDryRunEnvelope
    |-- _check_safety()                            --> warnings
    v
PaperclipOrderDryRunEnvelope
    |-- envelope_id
    |-- mode
    |-- status
    |-- dry_run_envelope_only (always True)
    |-- non_executing (always True)
    |-- non_submittable (always True)
    |-- broker_payload_forbidden (always True)
    |-- order_ticket_forbidden (always True)
    |-- accepted_for_cp15_design_only (always True)
    |-- ... veto metadata ...
    v
PaperclipOrderDryRunContract       (<-- build_dry_run_contract())
    |-- allowed_capability
    |-- explicitly_disallowed
    |-- NON_EXECUTION_STATEMENT
```

### 2.1 CP14 Source Files

| File | Role |
|------|------|
| `app/paperclip_order_dry_run_contract.py` | Contract dataclass, capability constants, NON_EXECUTION_STATEMENT |
| `app/paperclip_order_dry_run_validator.py` | `validate_cp13_veto_evidence()` — precondition checks |
| `app/paperclip_order_dry_run_store.py` | Sanitizer (`_FORCED_FALSE_FLAGS`), atomic read/write |
| `app/paperclip_order_dry_run_envelope.py` | Main envelope logic, guard checks, settings |
| `scripts/paperclip_order_dry_run_check_once.py` | CLI entry with `--fixture` support |
| `docs/PAPERCLIP_ORDER_DRY_RUN_ENVELOPE_CP14.md` | This document |

---

## 3. Modes

| Mode | Enabled | Description |
|------|---------|-------------|
| `DISABLED` | `enabled=False` | Envelope reports `BLOCKED` status |
| `DRY_RUN_ENVELOPE_ONLY` | `enabled=True` | Full envelope inspection (default) |

Only `DRY_RUN_ENVELOPE_ONLY` and `DISABLED` are allowed. No `REQUIRED`,
`ENFORCED`, or `AUTOMATIC` modes exist.

---

## 4. Envelope Status Values

| Status | Meaning |
|--------|---------|
| `PASSED` | All checks passed, envelope is ready for CP15 design |
| `BLOCKED` | Mode is `DISABLED` or prerequisites/guards failed |
| `BYPASSED` | Reserved for future CP15 use; not currently emitted |
| `INCONCLUSIVE` | Evidence is incomplete |

---

## 5. Guard Checks

The envelope checks the following prerequisites and guards. Any failure sets a
blocker code and returns `BLOCKED` status.

### 5.1 Prerequisite Checks

- CP13 veto artifact exists
- CP13 contract artifact exists
- CP13 package artifact exists
- CP13 status is `ACCEPTED_FOR_CP14_DRY_RUN_ENVELOPE_ONLY`
- CP12 recommendation binding present
- Symbol is in Final30 set
- Fact packet hash matches
- Session ID is non-empty and consistent
- Signed verdict is present and validated

### 5.2 Dangerous Guard Checks (all must be False)

- `can_execute_order`
- `can_submit_to_broker`
- `broker_payload_created` / `broker_payload_allowed` / `broker_payload_submittable`
- `order_ticket_created` / `order_ticket_allowed` / `order_ticket_submittable`
- `paper_broker_called`
- `broker_payload_schema_present` / `broker_route_present` / `broker_method_present`
- `executable_quantity_present` / `executable_price_present` / `order_type_present`
- `can_mutate_runtime` / `can_wire_session_loop`
- `exit_authority_enabled` / `halt_authority_enabled`
- Any `cp13_unsafe_flag` entries

---

## 6. Forced-False Sanitizer

Every dangerous flag listed in `_FORCED_FALSE_FLAGS` (store.py) is forced to
`False` during serialization, regardless of input. This applies to:

- `to_dict()` on the envelope dataclass
- `sanitize_dry_run_artifact()` on any artifact dict
- Atomic write operations to runtime data files

---

## 7. Safety Tags

Every envelope output includes the following safety tags:

```
CP14_ORDER_DRY_RUN_ENVELOPE
DRY_RUN_ENVELOPE_ONLY
DRY_RUN_ARTIFACT_ONLY
NON_EXECUTING
NON_SUBMITTABLE
READY_FOR_CP15_DESIGN_ONLY
NO_ORDER_EXECUTION
NO_PAPER_ORDER_EXECUTION
NO_LIVE_ORDER_EXECUTION
NO_BROKER_PAYLOAD
NO_ORDER_TICKET
NO_BROKER_CALL
NO_PAPER_BROKER_CALL
NO_DHAN_CALLS
NO_RUNTIME_AUTHORITY
NO_REQUIRED_MODE
NO_BLOCKING
NO_ENFORCEMENT
NO_AUTOMATIC_PROMOTION
NO_RUNTIME_CONFIG_MUTATION
NO_SESSION_LOOP_WIRING
NO_AGENT_BRIDGE_CHANGE
NO_BROKER_PATH_CHANGE
NO_EXIT_AUTHORITY
NO_HALT_AUTHORITY
CP13_VETO_BOUND
CP12_RECOMMENDATION_BOUND
FINAL30_BOUND
FACT_PACKET_BOUND
SIGNED_VERDICT_BOUND
LEGACY_41_IGNORED_FOR_AUTHORITY
```

---

## 8. Non-Execution Statement

> **PAPER ORDER DRY-RUN ENVELOPE — NON-EXECUTING, NON-SUBMITTABLE, ARTIFACT-ONLY**
>
> This envelope is a **read-only, display-only, audit-only** artifact.
> It **does not** place, submit, or execute any paper or live order.
> It **does not** call the paper broker, broker, or Dhan provider.
> It **does not** create, carry, or expose any broker payload or order ticket.
> It **does not** mutate runtime configuration, wire session loops, or modify
> agent bridge state.
> This envelope is **ready for CP15 design discussion only**.
>
> **No order has been placed. No order will be placed by this envelope.**

---

## 9. Dashboard Integration

CP14 adds a display-only section to `paperclip_dashboard.py`:

```
=== PAPERCLIP ORDER DRY-RUN ENVELOPE — CP14 ===
Mode: DRY_RUN_ENVELOPE_ONLY
Status: PASSED
Envelope ID: env-...
Dry-run envelope only: True
Non-executing: True
Non-submittable: True
Broker payload forbidden: True
Order ticket forbidden: True
Accepted for CP15 design only: True
Blockers: []
Warnings: []
```

The section is suffix-only: it reads an envelope from the store and prints it.
It does not call `run_dry_run_envelope()` or execute any order code.

---

## 10. Transition to CP15

CP14 explicitly blocks itself from being promoted to CP15. CP15 is now
implemented as a default-disabled, audit-only Agent Bridge dry-run hook.

CP15:

1. Reads cached CP14 dry-run envelope artifact (not CP14 source calls).
2. Revalidates CP14 ready status, binding fields, and dangerous flags.
3. Attaches audit-only bridge context when CP14 envelope is valid and ready.
4. Skips context (never blocks) when evidence is missing, malformed, or unsafe.
5. Default Agent Bridge behavior is unchanged — CP15 hook is opt-in via
   `dry_run_bridge_context` parameter.

See [CP15 — Agent Bridge Dry-Run Hook](./PAPERCLIP_ORDER_DRY_RUN_BRIDGE_CP15.md).

---

## 11. References

- [CP13 — Paperclip Entry Veto Gate](./PAPERCLIP_ENTRY_VETO_GATE_CP13.md)
- [CP15 — Agent Bridge Dry-Run Hook](./PAPERCLIP_ORDER_DRY_RUN_BRIDGE_CP15.md)
- Source: `app/paperclip_order_dry_run_envelope.py`
- Tests: `tests/test_paperclip_order_dry_run_*.py`
