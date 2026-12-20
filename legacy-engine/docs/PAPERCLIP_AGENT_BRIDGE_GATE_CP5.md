# CP5: Agent Bridge Entry Gate Hook

## Purpose

CP5 wires the CP4 Entry Gate foundation into the Agent Bridge so that paper-trade
candidates can optionally be gated by a signed Paperclip verdict before the broker
path is reached.

## Design Principle

**Default-Disabled.** The gate hook is injected via an optional `gate_config`
parameter on `approve_candidate_and_execute()`. When `gate_config` is `None`
(the default), the gate is completely skipped and existing behaviour is unchanged.

## Architecture

```
approve_candidate_and_execute(..., gate_config=None)
                                │
                    ┌───────────┴────────────┐
                    │ gate_config is None?    │
                    └───────────┬────────────┘
                              YES
                        ┌───────┴───────┐
                        │ Skip gate     │ → continue to paper_order()
                        └───────────────┘
                              NO
                        ┌───────┴───────┐
                        │ Gate mode?    │
                        └───────┬───────┘
                   ┌────────────┼────────────┐
               DISABLED   SHADOW_VALIDATE   REQUIRED
                   │            │               │
             skip gate    validate & log    validate &
             (continue)   (always allow)    block if invalid
```

### Files

| File | Role |
|------|------|
| `app/paperclip_agent_bridge_gate.py` | Bridge gate adapter — maps bridge candidate fields to CP4 gate fields, calls `check_entry_gate()`. Defines `PaperclipBridgeGateConfig`, `PaperclipBridgeGateResult`, `check_bridge_gate()`. |
| `app/agent_bridge.py` (modified) | `approve_candidate_and_execute()` now accepts an optional `gate_config` parameter. Gate check runs before `paper_order()` when `gate_config` is provided and active. |

### PaperclipBridgeGateConfig

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `mode` | `GateMode` | `DISABLED` | DISABLED / SHADOW_VALIDATE / REQUIRED |
| `verdict_envelope` | `dict \| None` | `None` | Signed CP4 entry-gate verdict envelope |
| `fact_packet` | `dict \| None` | `None` | CP2 fact packet used when building verdict |
| `final30_symbols` | `list[str] \| None` | `None` | Symbols in current Final30 lock |
| `consume_required_nonce` | `bool` | `True` | Must remain true in REQUIRED mode; disabling consumption fails closed |
| `ledger_path` | `Path \| None` | `None` | Path to nonce ledger file |

### PaperclipBridgeGateResult

| Field | Type | Description |
|-------|------|-------------|
| `should_continue` | `bool` | `True` if gate allows entry |
| `gate_mode` | `str` | Effective gate mode |
| `gate_status` | `str` | Gate status string |
| `allowed` | `bool` | Whether entry is allowed |
| `reason_codes` | `list[str]` | Machine-readable reason codes |
| `blockers` | `list[str]` | Human-readable blockers |
| `warnings` | `list[str]` | Human-readable warnings |
| `verdict_id` | `str` | Verdict ID from envelope |
| `candidate_id` | `str` | Candidate ID from envelope |
| `symbol` | `str` | Symbol from envelope |
| `nonce_consumed` | `bool` | Whether nonce was consumed |
| `action_effect` | `str` | Action effect string |

## Modes

### DISABLED (default, `gate_config=None` or `mode=DISABLED`)

Gate is skipped entirely. `check_bridge_gate()` returns immediately with
`should_continue=True`. No verdict, no nonce, no validation.

### SHADOW_VALIDATE (`mode=GateMode.SHADOW_VALIDATE`)

Gate validates the verdict and produces a decision, but **always allows**
the existing path to continue regardless of the validation result. The audit
result still reports `allowed=false` and `SHADOW_WOULD_BLOCK` when invalid; it does
not block. Useful for observing gate behaviour in production without risk.

### REQUIRED (`mode=GateMode.REQUIRED`)

Gate validates the verdict and **blocks entry** when validation fails
(missing verdict, missing signature, replay detected, nonce consumed,
scope violation, etc.). When validation succeeds, nonce may be consumed
and entry proceeds to `paper_order()`.

## Safety

- The hook **cannot** be activated by accident — it requires explicitly
  passing a `PaperclipBridgeGateConfig` with `mode != DISABLED`.
- All existing callers of `approve_candidate_and_execute()` pass no
  `gate_config`, so existing behaviour is completely unchanged.
- DISABLED mode returns `should_continue=True` without checking anything.
- SHADOW_VALIDATE returns `should_continue=True` even when verdict is invalid.
- REQUIRED mode is the only mode that can block entry.
- Nonce is consumed only on accept in REQUIRED mode (when all checks pass).
- Fixture HMAC-SHA256 is used for tests; no production key material.
- Candidate identity and execution terms come from the actual bridge record and
  re-risk result, never from the verdict being validated.
- Session and Final30 scope come from the expected fact packet. PAPER safety
  facts come from the already-checked bridge configuration.
- Adapter exceptions fail closed in REQUIRED and remain observe-only in SHADOW_VALIDATE.
- Active-mode responses and audit events include a sanitized gate result; raw
  nonces and signatures are not logged.

## Testing

See `tests/test_paperclip_agent_bridge_gate.py`,
`tests/test_paperclip_agent_bridge_hook.py`, and
`tests/test_paperclip_cp5_integration.py` for the full test suite.
