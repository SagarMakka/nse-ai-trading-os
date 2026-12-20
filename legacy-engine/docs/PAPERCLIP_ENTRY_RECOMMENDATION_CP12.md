# CP12 — Paperclip PAPER Entry Recommendation Authority

## Purpose

CP12 grants **controlled Paperclip PAPER entry recommendation authority**.

Paperclip may produce a safely-bound, non-executing, PAPER-only entry recommendation artifact for a Final30 symbol, based on valid evidence, CP11 approval, fact packet, session, and signed Paperclip verdict.

**CP12 does NOT execute orders.**

## Why CP12 Exists After CP11

CP11 defines the execution design gate — the constitution, authority boundaries, safety kernels, and limits for future Paperclip-controlled execution. CP12 is the first concrete capability built on that foundation.

CP12 represents the first step where Paperclip may produce a **recommendation artifact**. This is not execution — it is an advisory artifact that requires Python veto before any future action.

## Recommendation Authority vs Execution Authority

- **Recommendation authority**: Paperclip may create a non-executing entry recommendation artifact for Python veto review. No order, no broker call, no trade.
- **Execution authority**: Not granted in CP12. Paperclip may not execute orders, place paper/live orders, call broker/Dhan, or mutate runtime config.

## Python Veto Requirement

Every CP12 recommendation artifact has `python_veto_required: true`. The Python veto marker means:

- The artifact is advisory only
- A Python safety kernel must review and explicitly approve before any execution could proceed in a future CP
- The recommender (Paperclip) cannot bypass Python safety kernels

## CP11 Approval Precondition

CP12 requires CP11 approval (`HUMAN_APPROVED_FOR_CP12_DESIGN_ONLY`) as a mandatory precondition. Without this, CP12 produces `BLOCKED_BY_CP11`.

Missing CP11 artifacts (decision, authority contract, safety contract) produce `INSUFFICIENT_PRECONDITIONS`.

## Final30 Binding

The recommendation must bind to a Final30 symbol:

- `final30_symbols` must be non-empty
- `target_symbol` must be present in `final30_symbols`
- `final30_hash` must be present

Violations produce `BLOCKED_BY_FINAL30`.

## Fact Packet Binding

The recommendation must bind to a fact packet:

- `fact_packet_hash` must be present
- `fact_packet_hash` must match the bound `final30_hash`
- `session_id` must be present

Violations produce `BLOCKED_BY_FACT_PACKET`.

## Signed Verdict Binding

The recommendation must bind to a signed Paperclip verdict:

- `signed_verdict_id` must be present
- `signed_verdict_hash` must be present
- `verdict_validated` must be true

Violations produce `BLOCKED_BY_SIGNED_VERDICT`.

## Artifact Behavior

CP12 produces artifacts in `data/paperclip_entry_recommendation/`:

- `latest_entry_recommendation.json` — recommendation artifact
- `latest_entry_recommendation_contract.json` — recommendation contract
- `latest_entry_recommendation_package.json` — full package

All dangerous execution flags are force-false in serialization.

Missing/corrupt artifact reads return None safely.

## Dashboard Interpretation

The dashboard includes a display-only CP12 section showing:

- Recommendation status, mode, symbol, side
- Runtime authority: DISABLED
- Order execution: DISABLED
- PAPER/live order execution: DISABLED
- Python veto: REQUIRED
- Final30, fact packet, signed verdict binding: VALID / INVALID / MISSING

No DB query, no mutation, no authority overclaim.

## Rollback Plan

- Remove `data/paperclip_entry_recommendation/` artifact files
- Disable `PaperclipEntryRecommendationSettings.enabled`
- Set mode to `DISABLED`
- Revert dashboard CP12 section changes
- Default disabled ensures no recommendation processing

## Safety Boundaries

- No `.env` read
- No credentials
- No Dhan call
- No provider/websocket call
- No runtime start
- No broker call
- No Paperclip DB query
- No old 41 deletion
- No commit/tag/stage
- No runtime config mutation
- No session loop wiring
- No agent_bridge/broker/risk changes
- No exit/halt authority

## Legacy 41 Isolation

Legacy Paperclip UI agents (approximately 41) remain ignored for runtime authority in CP12. They are preserved for audit only and cannot vote in CP2 shadow council.

## Next Checkpoint

**CP13** — Paperclip Python Entry Veto Gate.

CP13 implements a non-executing Python veto artifact gate that consumes CP12 recommendation evidence.
CP13 mode: `VETO_ONLY` or `DISABLED`. ACCEPT means CP14 dry-run-envelope eligibility only.
CP12 does not implement CP13.

See [PAPERCLIP_ENTRY_VETO_GATE_CP13.md](./PAPERCLIP_ENTRY_VETO_GATE_CP13.md).

## Honest Statement

```
CP12 does not execute orders.
CP12 does not place paper orders.
CP12 does not place live orders.
CP12 does not call broker.
CP12 does not call Dhan.
CP12 does not enable runtime authority.
CP12 does not enable REQUIRED mode.
CP12 does not block entries.
CP12 does not enable enforcement.
CP12 does not automatically promote Paperclip.
CP12 does not mutate runtime config.
CP12 does not wire active runtime session loop.
CP12 does not modify agent_bridge.
CP12 does not modify broker/risk/position-manager.
CP12 does not grant exit authority.
CP12 does not grant halt authority.
CP12 does not delete old Paperclip agents.
```
