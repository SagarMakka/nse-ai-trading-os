# CP7: Controlled Paperclip SHADOW Runtime Wiring

## Purpose

CP7 adds controlled SHADOW runtime wiring for the Paperclip Entry Gate.
It provides a safe, default-disabled adapter that can produce a SHADOW_VALIDATE
`gate_config` for the CP5 `agent_bridge` hook in observe-only mode.

CP7 does not enable production REQUIRED mode.
CP7 does not block entries.
CP7 does not change default runtime behavior.

## Why CP7 After CP6

CP6 built the policy/resolver layer that safely produces a CP5-compatible
`gate_config` but did not wire it into any runtime path. CP7 provides:

- A runtime settings object (`PaperclipShadowRuntimeSettings`)
- A context builder from runtime-like inputs
- A resolver that wraps CP6 policy in a shadow-only runtime path
- An optional helper to call `agent_bridge` with SHADOW gate config
- Audit artifacts in `data/paperclip_shadow_runtime/`
- Dashboard CP7 section (display-only)
- CLI proof tool (fixture-only)

## Architecture

```
Runtime candidate path (future CP8+)
→ PaperclipShadowRuntimeSettings (enabled=False, mode=DISABLED)
→ build_shadow_runtime_context() (trusted runtime context)
→ resolve_shadow_runtime_gate_config() (wraps CP6 policy with SHADOW guarantee)
→ ShadowRuntimeWiringDecision (includes optional CP5 gate_config)
→ call_agent_bridge_with_optional_shadow_gate() (optional helper)
```

Default-disabled path:
```
→ settings.enabled=False
→ no CP6 policy call
→ no gate_config
→ approve_fn called exactly like before
```

## Files

| File | Role |
|------|------|
| `app/paperclip_shadow_runtime_wiring.py` | Settings, context builder, resolver, optional helper |
| `app/paperclip_shadow_runtime_audit.py` | Sanitized atomic artifact writer/reader for `data/paperclip_shadow_runtime/` |
| `scripts/paperclip_shadow_runtime_wiring_check_once.py` | Fixture-only proof CLI |
| `app/paperclip_dashboard.py` (modified) | CP7 display-only section |
| `docs/PAPERCLIP_SHADOW_RUNTIME_WIRING_CP7.md` | This document |

## SHADOW Runtime Wiring Behavior

### DISABLED (default)

- `enabled=False`, mode `DISABLED`.
- No CP6 policy call.
- No gate_config produced.
- No context required.
- Existing runtime behavior unchanged.

### SHADOW_VALIDATE (explicit opt-in)

- `enabled=True`, mode `SHADOW_VALIDATE`.
- Builds a CP6 policy decision in SHADOW_VALIDATE mode.
- Produces a `PaperclipBridgeGateConfig` with `GateMode.SHADOW_VALIDATE`.
- Never blocks runtime (`allowed_to_continue` always True).
- Never consumes nonce.
- Reports would-block for invalid verdicts, binding mismatches, unsafe flags.
- Never claims runtime authority.

## Settings

```python
PaperclipShadowRuntimeSettings(
    enabled=False,
    mode="DISABLED",
    source="dry_run",
    dry_run=True,
    runtime_authority_enabled=False,
    production_required_enabled=False,
    allow_required=False,
    allow_blocking=False,
)
```

- `allow_required` and `allow_blocking` must always be False in CP7.
- Validation rejects any setting that would enable authority or blocking.

## Binding Rules

CP7 preserves CP4–CP6 binding rules:
- `candidate_id`, `symbol`, `strategy_id`, `direction` from the actual candidate
  record must match the verdict envelope.
- `fact_id`, `fact_hash`, `run_id`, `session_id`, `cycle_id`, `final30_lock_id`
  from trusted context must match the fact packet.
- `fact_hash` is recomputed from the trusted fact packet.
- Expected candidate values are sourced from the actual candidate record, never
  from the verdict being validated.

In SHADOW:
- Mismatches produce would-block audit.
- Runtime continues unaffected.
- Nonce not consumed.

## Nonce and Replay

- DISABLED: no nonce interaction.
- SHADOW_VALIDATE: no nonce consumption; `consume_required_nonce=False`.
- Replay is reported as would-block in SHADOW, not consumed.
- Raw nonce never written to artifacts.

## Audit / Artifacts

Directory: `data/paperclip_shadow_runtime/`

Files:
- `latest_shadow_runtime_wiring_decision.json`
- `latest_shadow_runtime_gate_check.json`

Rules:
- Atomic writes (temp file + rename).
- Sanitized output (no raw nonce, no signature, no credentials).
- Authority flags forced to False in sanitized output.
- No Paperclip DB writes.

## Optional Helper

`call_agent_bridge_with_optional_shadow_gate()` is a safe wrapper:

- Disabled: calls `approve_fn` without `gate_config` — exact original shape.
- SHADOW_VALIDATE: calls `approve_fn` with `gate_config` only if resolved safely.
- Never passes REQUIRED config.
- Never blocks the call.
- Returns the wiring decision so the caller can audit it separately.
- Resolver failures fall back to the original call shape without `gate_config`.

## CLI Proof Tool

```bash
python scripts/paperclip_shadow_runtime_wiring_check_once.py --fixture
python scripts/paperclip_shadow_runtime_wiring_check_once.py --fixture --json
python scripts/paperclip_shadow_runtime_wiring_check_once.py --fixture --mode DISABLED
python scripts/paperclip_shadow_runtime_wiring_check_once.py --fixture --mode SHADOW_VALIDATE
python scripts/paperclip_shadow_runtime_wiring_check_once.py --fixture --mode SHADOW_VALIDATE --tamper-candidate
python scripts/paperclip_shadow_runtime_wiring_check_once.py --fixture --mode SHADOW_VALIDATE --unsafe-flags
```

All modes: fixture-only, dry-run, no Dhan, no broker, no Paperclip DB.

## Dashboard

CP7 section shows:
- Status: `SHADOW_WIRING_READY` / `DEFAULT_DISABLED`
- Default mode: `DISABLED`
- Runtime authority: `DISABLED_BY_DEFAULT`
- Blocking: `DISABLED`
- Production REQUIRED mode: `NOT_AVAILABLE_IN_CP7`
- Latest wiring decision from cached artifact
- Legacy 41: `IGNORED_FOR_RUNTIME_AUTHORITY`

## Safety

- Default mode is DISABLED — no behavior change.
- SHADOW_VALIDATE cannot block, cannot consume nonce, cannot enable authority.
- REQUIRED mode unavailable.
- `allow_required` and `allow_blocking` rejected by validation.
- No `.env` read or environment variable activation.
- No broker/order/exit/halt path changes.
- Runtime authority flags always False.

## What CP7 Does NOT Do

- Does NOT wire the runtime session loop (paper_session_loop untouched).
- Does NOT enable REQUIRED mode.
- Does NOT enable blocking.
- Does NOT change default broker/order behavior.
- Does NOT modify agent_bridge.py.
- Does NOT modify paper_broker, risk_engine, position_manager.
- Does NOT implement exit governance.
- Does NOT implement halt governance.
- Does NOT delete old Paperclip agents.
- Does NOT mutate Paperclip DB.
- Does NOT read `.env`.
- Does NOT call Dhan.
- Does NOT start/stop runtime.
- Does NOT commit/tag/stage/reset/checkout.

## Rollback

To disable CP7: ensure `PaperclipShadowRuntimeSettings` is never constructed
with `enabled=True`. Default settings produce no behavior change.
Remove or ignore `data/paperclip_shadow_runtime/*` artifacts.

## Next Checkpoint

CP8 (planned): Controlled SHADOW-to-REQUIRED evaluation — after extended
shadow validation proves correctness in production-like conditions.
CP8 may wire the resolver into a controlled runtime session path.
