# Paperclip PAPER Execution Rehearsal Harness — CP17

**Status:** FIXTURE_ONLY_PAPER_EXECUTION_REHEARSAL_READY  
**Version:** CP17_PAPER_EXECUTION_REHEARSAL_VERSION (see source)  
**Prerequisite:** CP16 null-adapter preview/contract with `PREVIEW_READY_FOR_CP17_FIXTURE_REHEARSAL_ONLY`

---

## 1. Purpose

CP17 defines a **fixture-only rehearsal harness** that proves the future PAPER
execution adapter chain can be checked end-to-end without creating any
executable order path.

CP17 does **not** implement CP18.  
CP17 does **not** place paper orders.  
CP17 does **not** place live orders.  
CP17 does **not** call `paper_broker`.  
CP17 does **not** call broker.  
CP17 does **not** call Dhan.  
CP17 does **not** call provider.  
CP17 does **not** create broker payloads.  
CP17 does **not** create executable order tickets.  
CP17 does **not** create executable quantity, price, or order type.  
CP17 does **not** mutate runtime config.  
CP17 does **not** wire active runtime session loop.  
CP17 does **not** change Agent Bridge.  
CP17 does **not** enable runtime authority.  
CP17 does **not** enable REQUIRED mode.  
CP17 does **not** block runtime entries.  
CP17 does **not** enable enforcement.  
CP17 does **not** automatically promote Paperclip.  
CP17 does **not** grant exit authority.  
CP17 does **not** grant halt authority.  
CP18 remains future disabled design only.

---

## 2. Architecture

```
CP16 Null-Adapter Preview + Contract (fixture)
    |
    v
CP17 Rehearsal Policy (default DISABLED)
    |
    v
CP17 Rehearsal Contract Builder (validates CP16/CP15/CP14/CP13/CP12 chain)
    |
    v
CP17 Rehearsal Harness (rehearses validation sequence in memory)
    |
    v
CP17 Rehearsal Report (display-only, non-executing)
    |
    v
CP17 Store (atomic sanitized artifacts under data/paperclip_paper_execution_rehearsal/)
```

### 2.1 Source Files

| File | Role |
|------|------|
| `app/paperclip_paper_execution_rehearsal_policy.py` | Policy settings, mode, safety defaults |
| `app/paperclip_paper_execution_rehearsal_contract.py` | Contract dataclass, full chain validation |
| `app/paperclip_paper_execution_rehearsal_harness.py` | Fixture-only rehearsal harness |
| `app/paperclip_paper_execution_rehearsal_report.py` | Display-only rehearsal report |
| `app/paperclip_paper_execution_rehearsal_store.py` | Sanitizer, atomic read/write |
| `scripts/paperclip_paper_execution_rehearsal_check_once.py` | CLI with `--fixture` and adversarial flags |

---

## 3. Modes

| Mode | Enabled | Description |
|------|---------|-------------|
| `DISABLED` | `enabled=False` | All CP17 artifacts report NOOP status |
| `FIXTURE_ONLY_REHEARSAL` | `enabled=True` | Full rehearsal harness evaluation (fixture-only) |

---

## 4. Status Values

### Success

- `REHEARSAL_READY_FOR_CP18_DISABLED_DESIGN_ONLY`

### Blocked

- `REHEARSAL_BLOCKED_MISSING_CP16_PREVIEW`
- `REHEARSAL_BLOCKED_UNSAFE_CP16_PREVIEW`
- `REHEARSAL_BLOCKED_MISSING_CP15_AUDIT`
- `REHEARSAL_BLOCKED_UNSAFE_CP15_AUDIT`
- `REHEARSAL_BLOCKED_MISSING_CP14_ENVELOPE`
- `REHEARSAL_BLOCKED_UNSAFE_CP14_ENVELOPE`
- `REHEARSAL_BLOCKED_MISSING_CP13_VETO`
- `REHEARSAL_BLOCKED_UNSAFE_CP13_VETO`
- `REHEARSAL_BLOCKED_MISSING_CP12_RECOMMENDATION`
- `REHEARSAL_BLOCKED_UNSAFE_CP12_RECOMMENDATION`
- `REHEARSAL_BLOCKED_FINAL30_MISMATCH`
- `REHEARSAL_BLOCKED_FACT_PACKET_MISMATCH`
- `REHEARSAL_BLOCKED_SESSION_MISMATCH`
- `REHEARSAL_BLOCKED_SIGNED_VERDICT_MISMATCH`
- `REHEARSAL_BLOCKED_DANGEROUS_EXECUTION_FIELD`
- `REHEARSAL_BLOCKED_DANGEROUS_AUTHORITY_FIELD`
- `REHEARSAL_BLOCKED_INVALID_MODE`

---

## 5. CLI Usage

```bash
# Successful fixture-only rehearsal
python scripts/paperclip_paper_execution_rehearsal_check_once.py --fixture

# JSON output
python scripts/paperclip_paper_execution_rehearsal_check_once.py --fixture --json

# Adversarial — unsafe CP16 preview
python scripts/paperclip_paper_execution_rehearsal_check_once.py --fixture --inject-unsafe-cp16

# All adversarial flags are supported:
# --inject-unsafe-cp16, --inject-broker-payload, --inject-order-ticket,
# --inject-executable-quantity, --inject-executable-price, --inject-order-type,
# --inject-paper-broker-call, --inject-broker-call, --inject-dhan-call,
# --inject-provider-call, --inject-runtime-authority,
# --inject-agent-bridge-authority, --inject-session-wiring,
# --inject-required-mode, --inject-blocking, --inject-enforcement,
# --inject-automatic-promotion, --inject-exit-authority, --inject-halt-authority,
# --final30-mismatch, --fact-hash-mismatch, --session-mismatch,
# --signed-verdict-mismatch, --missing-cp16-preview, --missing-cp15-audit,
# --missing-cp15-package,
# --missing-cp14-envelope, --missing-cp13-veto, --missing-cp12-recommendation
```

---

## 6. Dashboard Section

If present in the dashboard, the CP17 section must:
- Be display-only
- State fixture-only rehearsal
- State no execution, no paper order, no live order
- State no broker payload, no order ticket
- State no executable quantity/price/order type
- State no paper_broker, no broker/Dhan/provider
- State no runtime authority, no Agent Bridge authority
- State no session-loop wiring, no exit/halt authority
- State CP18 is future disabled design only

---

## 7. Next Checkpoint

CP18 — Future disabled design only (not implemented in CP17).

---

## 8. Rollback Plan

1. Delete `data/paperclip_paper_execution_rehearsal/` directory
2. Delete CP17 source files from `app/`
3. Delete CP17 tests from `tests/`
4. Delete CP17 CLI from `scripts/`
5. Revert dashboard changes
6. Remove CP17 section from docs
