# Paperclip Agent Bridge Dry-Run Hook — CP15

**Status:** DEFAULT_DISABLED_AUDIT_ONLY_HOOK_READY  
**Version:** CP15_AGENT_BRIDGE_DRY_RUN_HOOK_VERSION (see source)  
**Prerequisite:** CP14 Envelope with `DRY_RUN_ENVELOPE_READY_FOR_CP15_DESIGN_ONLY`

---

## 1. Purpose

CP15 is the first carefully controlled Agent Bridge touch after CP14. It adds a
**default-disabled, audit-only hook** that can observe and validate a CP14
dry-run envelope without submitting anything, without calling broker, and
without changing default Agent Bridge behavior.

CP15 does **not** implement CP16.
CP15 does **not** place orders.
CP15 does **not** mutate runtime config.

---

## 2. Architecture

```
CP14 Dry-Run Envelope (cached artifact)
    |
    v
CP15 Bridge Policy (default DISABLED)
    |
    v
CP15 Bridge Context Builder (revalidates CP14 bindings)
    |
    v
CP15 Bridge Audit (inert audit artifact)
    |
    v
Optional Agent Bridge audit log entry (when dry_run_bridge_context provided)
```

### Component layers

| Layer | File | Responsibility |
|-------|------|----------------|
| Policy | `paperclip_order_dry_run_bridge_policy.py` | `PaperclipOrderDryRunBridgePolicy` — settings, mode, dangerous flags |
| Context | `paperclip_order_dry_run_bridge_context.py` | `PaperclipOrderDryRunBridgeContext` — envelope revalidation, binding checks |
| Audit | `paperclip_order_dry_run_bridge_audit.py` | `PaperclipOrderDryRunBridgeAudit` — audit artifact, store, `run_bridge_hook()` |

---

## 3. Policy

`PaperclipOrderDryRunBridgePolicy` defines:

- **enabled** (default `False`)
- **mode**: `DISABLED` | `AUDIT_ONLY` (default `DISABLED`)
- **source**: fixture / cached_artifact / local_json
- **audit_only**: always `True` when AUDIT_ONLY
- **allowed_to_continue_always**: always `True`
- **agent_bridge_dry_run_hook_enabled**: `True` only when mode is AUDIT_ONLY
- All dangerous/execution flags forced `False`

Invalid modes fall back to `DISABLED`.

---

## 4. Bridge Context

`build_bridge_context(policy, envelope)` revalidates the CP14 envelope:

1. If **DISABLED** → `DISABLED_NOOP`
2. If **envelope is None** → `AUDIT_SKIPPED_INSUFFICIENT_PRECONDITIONS`
3. If **envelope is malformed** → `AUDIT_SKIPPED_INVALID_ENVELOPE`
4. If **CP14 status/mode not ready** → `AUDIT_SKIPPED_CP14_NOT_READY`
5. If **CP14 contains dangerous flags** → `AUDIT_SKIPPED_SAFETY`
6. If **missing required bindings** (session, final30, fact, verdict, cp13, cp12) → `AUDIT_SKIPPED_INSUFFICIENT_PRECONDITIONS`
7. If **clean and ready** → `AUDIT_ATTACHED_DRY_RUN_CONTEXT_ONLY`

All paths return `allowed_to_continue=True`.
No path blocks, enforces, or changes order decisions.

---

## 5. Bridge Audit

`PaperclipOrderDryRunBridgeAudit` is an inert artifact with:

- **outcome**: DISABLED_NOOP / ATTACHED / SKIPPED_*
- **agent_bridge_default_behavior_changed**: always `False`
- **audit_only**: always `True`
- **allowed_to_continue**: always `True`
- **no_execution**, **no_broker_payload**, **no_order_ticket**: always `True`
- **no_runtime_mutation**, **no_session_wiring**: always `True`

Artifacts are written atomically to `data/paperclip_order_dry_run_bridge/`.

---

## 6. Agent Bridge Hook

`approve_candidate_and_execute()` gains an optional `dry_run_bridge_context`
parameter (default `None`). When provided, the context is logged to the bridge
audit log. When absent or `None`, behavior is identical to pre-CP15.

The hook:
- Does **not** change default behavior.
- Does **not** affect allow/deny/reject decisions.
- Does **not** create broker payload or order ticket.
- Does **not** call paper_broker or broker.

---

## 7. CP14 Evidence

CP15 reads cached CP14 artifacts — not live CP14 calls. Missing, malformed, or
unsafe artifacts cause context attachment to be skipped but never block the
Agent Bridge.

Revalidated bindings:
- CP14 status is `DRY_RUN_ENVELOPE_READY_FOR_CP15_DESIGN_ONLY`
- CP14 mode is `DRY_RUN_ENVELOPE_ONLY`
- `session_id` present
- `final30_hash` present
- `fact_packet_hash` present
- `signed_verdict_id` present
- `cp13_veto_id` present
- `cp12_recommendation_id` present
- No dangerous/execution flags `True`

---

## 8. Dashboard

CP15 adds a display-only section to the Paperclip dashboard:

```
Paperclip Agent Bridge Dry-Run Hook — CP15
Status: ATTACHED_FOR_AUDIT_ONLY / SKIPPED_* / DISABLED / NO_REPORT
Mode: AUDIT_ONLY / DISABLED
Default enabled: FALSE
Audit-only: TRUE
Allowed to continue: TRUE
Can influence order decision: FALSE
Order execution: DISABLED
... (all execution/runtime/authority: DISABLED)
Attached means: AUDIT_ONLY_CONTEXT
Ready means: CP16_TEST_ONLY_ADAPTER_DESIGN_ONLY
CP14/CP13/CP12/Final30/Fact/SignedVerdict binding: VALID / INVALID / MISSING
Legacy 41: IGNORED_FOR_RUNTIME_AUTHORITY
```

---

## 9. CLI

`scripts/paperclip_order_dry_run_bridge_check_once.py` runs with `--fixture`.

Example:
```bash
python scripts/paperclip_order_dry_run_bridge_check_once.py --fixture
python scripts/paperclip_order_dry_run_bridge_check_once.py --fixture --json
python scripts/paperclip_order_dry_run_bridge_check_once.py --fixture --mode DISABLED
python scripts/paperclip_order_dry_run_bridge_check_once.py --fixture --missing-cp14-envelope
python scripts/paperclip_order_dry_run_bridge_check_once.py --fixture --inject-broker-payload
```

Output includes safety tags covering all 35+ no-execution/no-authority claims.

---

## 10. Safety Boundaries

CP15 does **not** execute orders.
CP15 does **not** place paper orders.
CP15 does **not** place live orders.
CP15 does **not** create broker payloads.
CP15 does **not** create executable order tickets.
CP15 does **not** call paper_broker.
CP15 does **not** call broker.
CP15 does **not** call Dhan.
CP15 does **not** enable runtime authority.
CP15 does **not** enable REQUIRED mode.
CP15 does **not** block runtime entries.
CP15 does **not** enable enforcement.
CP15 does **not** automatically promote Paperclip.
CP15 does **not** mutate runtime config.
CP15 does **not** wire active runtime session loop.
CP15 does **not** change default Agent Bridge behavior.
CP15 does **not** modify broker/risk/position-manager.
CP15 does **not** grant exit authority.
CP15 does **not** grant halt authority.
CP15 does **not** delete old Paperclip agents.

---

## 11. Dangerous Flags

All dangerous flags serialize as `False` in policy, context, audit, store
sanitizer, CLI JSON, and dashboard. The full list covers runtime authority,
order execution, broker payload, order ticket, broker/Dhan calls, runtime
mutation, session wiring, agent bridge changes, exit/halt authority, and
executable field presence.

The only allowed non-execution flag is `agent_bridge_dry_run_hook_enabled`
which is `True` only when mode is `AUDIT_ONLY`.

---

## 12. Transition to CP16

CP15 is designed as a passive audit-only hook. The next checkpoint (CP16)
designs a **test-only PAPER execution adapter** using a **null adapter** that:

1. Reads CP15 bridge context + audit as input.
2. Revalidates the full CP15/CP14/CP13/CP12 chain.
3. Evaluates readiness for a future CP17 fixture-only rehearsal.
4. Refuses execution by design — the null adapter never creates broker
   payloads, order tickets, or executable fields.

CP16 is implemented in:
- [CP16 — Paperclip PAPER Execution Null Adapter](./PAPERCLIP_PAPER_EXECUTION_ADAPTER_CP16.md)

---

## 13. References

- [CP13 — Paperclip Entry Veto Gate](./PAPERCLIP_ENTRY_VETO_GATE_CP13.md)
- [CP14 — Paperclip Order Dry-Run Envelope](./PAPERCLIP_ORDER_DRY_RUN_ENVELOPE_CP14.md)
- Source: `app/paperclip_order_dry_run_bridge_{policy,context,audit}.py`
- CLI: `scripts/paperclip_order_dry_run_bridge_check_once.py`
- Tests: `tests/test_paperclip_order_dry_run_bridge_*.py`
