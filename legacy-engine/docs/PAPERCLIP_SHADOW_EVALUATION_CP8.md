# CP8: Extended Paperclip SHADOW Evaluation + Promotion Governance

## Purpose

CP8 evaluates CP7 SHADOW observations and decides whether shadow quality is
mature enough for future human review / next checkpoint review.

CP8 is advisory/evaluation only. CP8 does NOT enforce anything.

## Why CP8 After CP7

CP7 built the SHADOW runtime wiring layer that safely produces SHADOW_VALIDATE
gate configs. CP8 provides:

- Shadow evaluation event model (`ShadowEvaluationEvent`)
- Event normalizer with safety/violation/binding checks
- Metrics evaluator (`ShadowEvaluationMetrics`)
- Promotion governance decision engine
- Shadow evaluation store (sanitized atomic artifact writer)
- Dashboard CP8 section (display-only)
- CLI proof tool (fixture-only)

## Architecture

```
CP7 ShadowRuntimeWiringDecision
→ ShadowEvaluationEvent (normalized from CP7 decision dict)
→ ShadowEvaluationMetrics (counts, rates, leaks, anomalies)
→ evaluate_promotion_readiness() (PromotionGovernanceDecision)
→ write_shadow_evaluation_report() (atomic sanitized artifacts)
→ Dashboard reads cached artifacts (display-only)
```

## Files

| File | Role |
|------|------|
| `app/paperclip_shadow_evaluation.py` | Event dataclass, normalizer, metrics |
| `app/paperclip_promotion_governance.py` | Promotion decision engine |
| `app/paperclip_shadow_evaluation_store.py` | Sanitized atomic artifact writer/reader |
| `scripts/paperclip_shadow_evaluation_check_once.py` | Fixture-only proof CLI |
| `app/paperclip_dashboard.py` (modified) | CP8 display-only section |
| `docs/PAPERCLIP_SHADOW_EVALUATION_CP8.md` | This document |

## Shadow Evaluation Behavior

### Event Normalization (`normalize_shadow_event`)

Required fields (missing = INVALID):
- `event_id`
- `candidate_id`
- `fact_hash`
- `final30_lock_id`

Severe violations (SAFETY_VIOLATION):
- `runtime_authority_enabled` → authority_leak
- `production_required_enabled` → authority_leak
- `blocking_enabled` → blocking_leak
- `enforcement_enabled` → blocking_leak
- `required_mode_enabled` → blocking_leak
- `order_executed` / `exit_executed` / `halt_executed` / `broker_path_reached` → execution_leak

Binding anomalies (detected from blocker/warning text):
- `candidate_id_mismatch`, `symbol_mismatch`, `strategy_id_mismatch`, `direction_mismatch` → candidate_mismatch + binding_anomaly
- `fact_hash mismatch` → stale_fact + binding_anomaly
- `final30_lock_id mismatch` → final30_mismatch + binding_anomaly
- `symbol_not_in_final30`, `final30_symbols_mismatch` → final30_mismatch + binding_anomaly
- `fact_packet_hash_invalid` → stale_fact + binding_anomaly
- `legacy` or `legacy_agent` in blocker → legacy_agent_anomaly
- `nonce replay` or `nonce consumed` in blocker → nonce_replay_anomaly

## Promotion Governance Behavior

### Hard Blockers (NOT_ELIGIBLE)

Any of:
- authority_leak_detected
- blocking_leak_detected
- execution_leak_detected
- safety_violation_detected
- binding_anomaly_detected
- nonce_replay_anomaly_detected
- legacy_agent_anomaly_detected
- invalid_event_detected
- insufficient_sample_size

### Scoring

Confidence score starts at 100% and is reduced by:
- Low sample size (below 200)
- High would-block rate (above 10%)
- Unknown outcomes
- Low outcome coverage (below 50%)
- False allow risk

### Status Flow

- Blocker present + zero events → `NOT_ELIGIBLE` (collect_shadow_events_first)
- Blocker present + insufficient sample → `SHADOW_OBSERVATION_CONTINUE`
- Blocker present + other blockers → `NOT_ELIGIBLE` (resolve_blockers)
- No blockers + score >= 80 → `READY_FOR_HUMAN_REVIEW` (high confidence)
- No blockers + score >= 50 → `READY_FOR_HUMAN_REVIEW` (moderate confidence)
- No blockers + score < 50 → `SHADOW_OBSERVATION_CONTINUE`

### Safety

- `eligible=True` never enables enforcement
- `eligible=True` never enables runtime authority
- `eligible=True` never enables production REQUIRED
- `eligible=True` means READY_FOR_HUMAN_REVIEW, not REQUIRED mode

## CLI Proof Tool

```bash
python scripts/paperclip_shadow_evaluation_check_once.py --fixture
python scripts/paperclip_shadow_evaluation_check_once.py --fixture --json
python scripts/paperclip_shadow_evaluation_check_once.py --fixture --events 60
python scripts/paperclip_shadow_evaluation_check_once.py --fixture --inject-authority-leak
python scripts/paperclip_shadow_evaluation_check_once.py --fixture --inject-blocking-leak
python scripts/paperclip_shadow_evaluation_check_once.py --fixture --inject-binding-anomaly
python scripts/paperclip_shadow_evaluation_check_once.py --fixture --low-sample
```

All modes: fixture-only, dry-run, no Dhan, no broker, no Paperclip DB.

Output safety tags:
- `CP8_SHADOW_EVALUATION_GOVERNANCE`
- `EVALUATION_ONLY`
- `NO_RUNTIME_AUTHORITY`
- `NO_ORDER_EXECUTION`
- `NO_EXIT_EXECUTION`
- `NO_HALT_EXECUTION`
- `NO_DHAN_CALLS`
- `NO_PAPERCLIP_DB_MUTATION`
- `NO_AUTOMATIC_PROMOTION`
- `LEGACY_41_IGNORED_FOR_AUTHORITY`

## Dashboard

CP8 section shows:
- Status: `EVALUATION_READY` / `NO_REPORT`
- Runtime authority: `DISABLED_BY_DEFAULT`
- Production REQUIRED mode: `NOT_AVAILABLE_IN_CP8`
- Blocking: `DISABLED`
- Enforcement: `DISABLED`
- Latest evaluated events, valid events, would-block rate
- Latest safety violations, binding anomalies, outcome coverage
- Latest promotion status, blockers
- Legacy 41: `IGNORED_FOR_RUNTIME_AUTHORITY`

Dashboard reads only cached `data/paperclip_shadow_evaluation/` artifacts.
No Paperclip DB query, no mutation, no automatic promotion claim.

## Audit / Artifacts

Directory: `data/paperclip_shadow_evaluation/`

Files:
- `latest_shadow_evaluation_events.json`
- `latest_shadow_evaluation_report.json`
- `latest_promotion_governance_decision.json`

Rules:
- Atomic writes (temp file + rename).
- Sanitized output (no raw nonce, no signature, no credentials).
- Authority flags forced to False in sanitized output.
- No Paperclip DB writes.
- Do not stage runtime artifacts.

## Safety

- CP8 is evaluation/governance only.
- No runtime observation loop.
- No REQUIRED mode.
- No blocking.
- No automatic promotion.
- No runtime authority.
- No `.env` read or environment variable activation.
- No broker/order/exit/halt path changes.
- Runtime authority flags always False.

## What CP8 Does NOT Do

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

To disable CP8: remove or ignore `data/paperclip_shadow_evaluation/*` artifacts.
CP8 has no runtime hooks — removing artifacts eliminates all observable effects.

## Next Checkpoint

CP9 (planned): Paperclip SHADOW-to-REQUIRED runtime governance with controlled
human review integration. CP9 may wire evaluation results into a runtime
decision path for human approval.
