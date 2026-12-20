# CP6: Controlled Paperclip Entry Gate Runtime Wiring Policy

## Purpose

CP6 defines and implements the controlled runtime wiring policy layer for the
Paperclip Entry Gate. It answers: "When future runtime code wants to supply
`gate_config` to the CP5 agent bridge hook, what exact policy, context, safety
flags, fact packet, Final30 lock, candidate binding, verdict envelope, nonce
rules, and audit record must exist?"

CP6 is a **policy/resolver layer only**. It does not wire the runtime session
loop. It does not enable production REQUIRED mode. It does not change any
default runtime behavior.

## Why CP6 after CP5

CP5 installed a default-disabled Entry Gate hook inside
`approve_candidate_and_execute()` but deliberately left it without a controlled
policy layer. CP6 provides the missing policy, context validation, binding
checks, audit trail, and proof CLI so that future CP7+ can wire the runtime
session safely.

## Architecture

```
Trusted Python runtime facts / fixture facts
→ RuntimeGateContext (validated inputs)
→ RuntimeGatePolicyMode (DISABLED / SHADOW_VALIDATE / REQUIRED_TEST_ONLY)
→ resolve_runtime_gate_policy() (resolver)
→ RuntimeGatePolicyDecision (result with optional CP5 PaperclipBridgeGateConfig)
→ Future CP7+ runtime code may use the config
```

CP6 does NOT wire the resolver into the runtime session loop.
CP6 does NOT automatically pass `gate_config` into runtime trading.

## Files

| File | Role |
|------|------|
| `app/paperclip_runtime_gate_policy.py` | Policy modes, context extraction, safety checks, binding validation, resolver |
| `app/paperclip_runtime_gate_audit.py` | Sanitized atomic artifact writer/reader for `data/paperclip_runtime_gate/` |
| `scripts/paperclip_runtime_gate_policy_check_once.py` | Fixture-only proof CLI (dry-run, no Dhan, no broker, no DB) |
| `app/paperclip_dashboard.py` (modified) | CP6 display-only section |

## Policy Modes

### DISABLED (default)

- Resolver returns a no-op decision.
- No verdict, fact packet, candidate, or Final30 required.
- No nonce validation or consumption.
- No runtime authority.
- `should_supply_gate_config=False`.

### SHADOW_VALIDATE

- Resolver builds a `PaperclipBridgeGateConfig` with `GateMode.SHADOW_VALIDATE`.
- Requires complete trusted context (verdict, fact packet, Final30, candidate).
- Validates binding between context, fact packet, verdict, and Final30.
- Reports would-block audit when verdict is invalid but **never blocks**.
- Never consumes nonce.
- Does not claim runtime authority.

### REQUIRED_TEST_ONLY

- Resolver builds a `PaperclipBridgeGateConfig` with `GateMode.REQUIRED`.
- Requires all of: `fixture_mode=True`, explicit
  `test_authorized_required=True`, and `dry_run=True`.
- Requires complete trusted context.
- Validates all bindings strictly — fails closed on any mismatch.
- Checks live safety flags strictly.
- Verifies fact hash by recomputation.
- Nonce is consumed by CP5/CP4 REQUIRED semantics.
- **Never claims production runtime authority**.
- Not available without explicit authorization.

## Binding Rules

The resolver enforces that candidate/fact/Final30 context fields match the
verdict envelope where they should. Critical rules:

- `candidate_id`, `symbol`, `strategy_id`, `direction` from the actual candidate
  record must match the verdict envelope.
- `fact_id`, `fact_hash`, `run_id`, `session_id`, `cycle_id`, `final30_lock_id`
  from trusted context must match the fact packet.
- `fact_hash` is recomputed from the trusted fact packet and verified.
- `final30_symbols` must match between context and passed list.
- Candidate symbol from trusted context must be inside the fact packet's Final30.
- Expected candidate values are sourced from the actual candidate record, never
  from the verdict being validated.

## Nonce and Replay

- DISABLED: no nonce interaction.
- SHADOW_VALIDATE: validates if gate runs but never consumes.
- REQUIRED_TEST_ONLY: CP5/CP4 REQUIRED semantics apply — valid verdict consumes
  exactly once; replayed nonce blocks.
- Raw nonce is never written to artifacts.

## Audit / Artifacts

Directory: `data/paperclip_runtime_gate/`

Files:
- `latest_runtime_gate_policy_decision.json`
- `latest_runtime_gate_policy_check.json`

Rules:
- Atomic writes (temp file + rename).
- Sanitized output (no raw nonce, no signature, no credentials, no `.env`).
- No Paperclip DB writes.
- No `/home/paperclip/.paperclip` writes.

## Safety

- Default mode is DISABLED — no gate config supplied, no behavior change.
- SHADOW_VALIDATE cannot block.
- REQUIRED_TEST_ONLY unavailable without explicit authorization.
- Resolver never reads `.env`.
- Resolver never reads global config to auto-enable.
- Resolver never enables production REQUIRED mode.
- Runtime authority remains `False` in all modes.
- `paperclip_can_execute_orders`, `paperclip_can_execute_exits`, and
  `paperclip_can_execute_halts` remain `False` in all modes.
- No broker/order/exit/halt path changes by default.

## CLI Proof Tool

```bash
python scripts/paperclip_runtime_gate_policy_check_once.py --fixture
python scripts/paperclip_runtime_gate_policy_check_once.py --fixture --json
python scripts/paperclip_runtime_gate_policy_check_once.py --fixture --mode DISABLED
python scripts/paperclip_runtime_gate_policy_check_once.py --fixture --mode SHADOW_VALIDATE
python scripts/paperclip_runtime_gate_policy_check_once.py --fixture --mode REQUIRED_TEST_ONLY --test-authorized-required
```

All modes are fixture-only, dry-run, no Dhan, no broker, no Paperclip DB.

## Dashboard

CP6 section shows:
- Status: `POLICY_READY` / `DEFAULT_DISABLED`
- Default mode: `DISABLED`
- Runtime authority: `DISABLED_BY_DEFAULT`
- Production REQUIRED mode: `NOT_AVAILABLE_IN_CP6`
- Latest policy decision from cached artifact
- Legacy 41: `IGNORED_FOR_RUNTIME_AUTHORITY`

## Regression

CP1–CP5 behavior is unchanged:
- CP2 shadow council remains shadow-only.
- CP3 protocol remains validation-only.
- CP4 entry gate remains foundation-only.
- CP5 bridge hook remains default-disabled.
- agent_bridge default callers pass no `gate_config`.

## What CP6 Does NOT Do

- Does not wire the runtime session loop.
- Does not enable production REQUIRED mode.
- Does not globally pass `gate_config` into runtime.
- Does not change default broker/order behavior.
- Does not change broker internals.
- Does not change risk engine.
- Does not change position manager.
- Does not implement exit governance.
- Does not implement halt governance.
- Does not delete old 41 Paperclip agents.
- Does not mutate Paperclip DB.
- Does not read `.env`.
- Does not call Dhan.
- Does not start/stop runtime.
- Does not commit/tag/stage.

## Next Checkpoint

CP7 (planned): Active SHADOW runtime wiring — wire the policy resolver into
a controlled runtime session path with SHADOW_VALIDATE enforcement only.

CP8 (planned): Production REQUIRED enforcement — after extended shadow
validation proves correctness in production-like conditions.

## Rollback

To disable CP6: set policy mode to DISABLED (the default). Remove or ignore
`data/paperclip_runtime_gate/*` artifacts. No runtime behavior change.
