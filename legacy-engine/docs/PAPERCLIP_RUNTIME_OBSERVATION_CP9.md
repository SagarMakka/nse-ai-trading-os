# CP9: Paperclip SHADOW Runtime Observation

## Purpose

CP9 adds a controlled SHADOW observation layer that captures runtime-like candidate observations and connects them to CP7/CP8-style evidence — without changing trading behavior or enabling authority.

CP9 is observation-only. It does NOT add REQUIRED mode, blocking, runtime authority, automatic promotion, runtime session wiring, order execution, Dhan calls, Paperclip DB mutation, or old 41 deletion.

## Why CP9 After CP8

CP8 built the evaluation and promotion governance stack. CP9 provides:

- Runtime observation settings, input model, and decision (`PaperclipRuntimeObservationSettings`, `RuntimeObservationInput`, `RuntimeObservationDecision`)
- Controlled observation pipeline with safety/execution/authority detection
- Observation-to-evaluation bridge (builds CP8-compatible evaluation events from observations)
- Sanitized atomic observation store (separate from CP8 store)
- Report builder combining CP7+CP8 evidence
- Dashboard CP9 display-only section
- CLI proof tool (fixture-only, DISABLED + SHADOW_OBSERVE modes)

## Architecture

```
CP7 ShadowRuntimeWiringDecision (optional)
  → observe_runtime_candidate() → RuntimeObservationDecision
  → build_evaluation_event_from_observation() → ShadowEvaluationEvent
  → build_governance_from_evaluation_events() → PromotionGovernanceDecision
  → write_runtime_observation() → data/paperclip_runtime_observation/*.json
  → Dashboard reads cached artifacts (display-only)
```

The `call_with_runtime_observation()` wrapper allows safe injection into existing call paths — observation is parallel, never blocking, never modifying the original call_fn result.

## Files

| File | Role |
|------|------|
| `app/paperclip_runtime_observation.py` | Settings, input model, decision, observation logic, evaluation bridge, governance, wrapper |
| `app/paperclip_runtime_observation_store.py` | Sanitized atomic artifact writer/reader (separate from CP8 store) |
| `app/paperclip_runtime_observation_report.py` | Report builder from observation+events+governance |
| `scripts/paperclip_runtime_observation_check_once.py` | Fixture-only proof CLI |
| `app/paperclip_dashboard.py` (modified) | CP9 display-only section |
| `docs/PAPERCLIP_RUNTIME_OBSERVATION_CP9.md` | This document |

## Behavior

### Modes

| Mode | Behavior |
|------|----------|
| `DISABLED` | No-op; returns immediately with status `DISABLED_NOOP` |
| `SHADOW_OBSERVE` | Runs observation pipeline; always returns `allowed_to_continue=True` |

Only `DISABLED` and `SHADOW_OBSERVE` are valid. A `REQUIRED` mode is intentionally absent in CP9.

### Observation Pipeline (`observe_runtime_candidate`)

1. If disabled → `DISABLED_NOOP`, immediate return
2. Validate settings (all authority/enforcement flags must be False)
3. Extract candidate context (candidate_id, symbol, strategy, fact_id, fact_hash, final30_lock_id)
4. Check safety flags from context and shadow_decision:
   - `runtime_authority_enabled`, `production_required_enabled`, `blocking_enabled`, `required_mode_enabled`, `enforcement_enabled`
   - `broker_path_reached`, `order_executed`, `exit_executed`, `halt_executed` from observation context
   - Shadow decision broker/order execution
5. If violations found → `SAFETY_VIOLATION_OBSERVED`
6. If blockers present → `INVALID_OBSERVATION`
7. If warnings present → `OBSERVED_WITH_WARNINGS`
8. Otherwise → `OBSERVED`

All paths return `allowed_to_continue=True`. Safety observations are bridged as
ineligible CP8 evidence but never block or suppress the original runtime call.

### Evaluation Bridge

`build_evaluation_event_from_observation()` converts a `RuntimeObservationInput` + `RuntimeObservationDecision` into a `ShadowEvaluationEvent` (CP8-compatible).

`build_governance_from_evaluation_events()` runs promotion governance over observation-derived evaluation events.

### Wrapper

`call_with_runtime_observation(call_fn, candidate, ...)` runs observation before `call_fn`, returns `(call_fn_result, observation_decision)`. Never suppresses `call_fn`.

## CLI Proof Tool

```bash
python scripts/paperclip_runtime_observation_check_once.py --fixture
python scripts/paperclip_runtime_observation_check_once.py --fixture --json
python scripts/paperclip_runtime_observation_check_once.py --fixture --mode DISABLED
python scripts/paperclip_runtime_observation_check_once.py --fixture --mode SHADOW_OBSERVE
python scripts/paperclip_runtime_observation_check_once.py --fixture --missing-shadow
python scripts/paperclip_runtime_observation_check_once.py --fixture --inject-safety-violation
python scripts/paperclip_runtime_observation_check_once.py --fixture --inject-execution-leak
python scripts/paperclip_runtime_observation_check_once.py --fixture --low-sample
```

All modes: fixture-only, dry-run, no Dhan, no broker, no Paperclip DB.

Output safety tags:
- `CP9_RUNTIME_OBSERVATION`
- `OBSERVATION_ONLY`
- `NO_RUNTIME_AUTHORITY`
- `NO_ORDER_EXECUTION`
- `NO_EXIT_EXECUTION`
- `NO_HALT_EXECUTION`
- `NO_DHAN_CALLS`
- `NO_PAPERCLIP_DB_MUTATION`
- `NO_AUTOMATIC_PROMOTION`
- `LEGACY_41_IGNORED_FOR_RUNTIME_AUTHORITY`

## Dashboard

CP9 section shows:
- Status: `OBSERVATION_READY` / `NO_REPORT`
- Runtime authority: `DISABLED_BY_DEFAULT`
- Production REQUIRED mode: `NOT_AVAILABLE_IN_CP9`
- Blocking: `DISABLED`
- Enforcement: `DISABLED`
- Latest observation mode, status
- Latest safety/execution warnings
- Legacy 41: `IGNORED_FOR_RUNTIME_AUTHORITY`

Dashboard reads only cached `data/paperclip_runtime_observation/` artifacts.
No Paperclip DB query, no mutation, no automatic promotion claim.

## Audit / Artifacts

Directory: `data/paperclip_runtime_observation/`

Files:
- `latest_runtime_observation.json` (observation decision)
- `latest_runtime_observation_report.json` (summary report)
- `latest_runtime_observation_events.json` (evaluation events, if any)

Rules:
- Atomic writes (temp file + rename).
- Sanitized output (no raw nonce, no signature, no credentials).
- Authority flags forced to False in sanitized output.
- Broker execution capability flags forced to False.
- No Paperclip DB writes.
- Do not stage runtime artifacts.

## Safety

- CP9 is observation-only.
- No REQUIRED mode.
- No blocking.
- No runtime authority.
- No automatic promotion.
- No `.env` read or environment variable activation.
- No broker/order/exit/halt path changes.
- Runtime authority flags always False in all decisions and artifacts.
- `LIVE_NOT_ALLOWED` invariant preserved.
- `call_with_runtime_observation` never suppresses original call_fn.

## What CP9 Does NOT Do

- Does NOT enable runtime authority.
- Does NOT enable REQUIRED mode.
- Does NOT enable blocking.
- Does NOT wire runtime session loop.
- Does NOT place orders.
- Does NOT call Dhan.
- Does NOT touch `.env`.
- Does NOT mutate Paperclip DB.
- Does NOT delete old 41 agents.
- Does NOT modify broker/risk/position-manager/agent_bridge.
- Does NOT commit/tag/stage/stash/reset/checkout.

## Rollback

To disable CP9: remove or ignore `data/paperclip_runtime_observation/*` artifacts.
CP9 has no runtime hooks — removing artifacts eliminates all observable effects.
