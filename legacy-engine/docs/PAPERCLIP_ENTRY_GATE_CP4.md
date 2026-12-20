# CP4 — Paperclip Entry Gate Enforcement Foundation

## Purpose

CP4 implements a hardened Entry Gate foundation that can validate and consume signed
Paperclip Entry Committee verdicts, reject bypasses when the gate is enabled, and
prove that the future enforcement path is safe.

CP4 is **foundation only**. It does not enable production runtime authority, does not
place orders, and does not change any default runtime behavior.

## Why CP4 Is Not Full Production Enforcement

- Default gate mode is `DISABLED` — existing runtime behavior is unchanged.
- `REQUIRED` mode is opt-in only, never the default.
- `SHADOW_VALIDATE` mode validates verdicts but never blocks.
- No paper broker, risk engine, position manager, or exit path is modified.
- No Dhan calls, no credentials read, no Paperclip DB mutation.
- No old 41 legacy agents are deleted or mutated.

## Entry Gate Modes

| Mode             | Nonce Consumed | Blocks Entry | Default |
|------------------|---------------|--------------|---------|
| `DISABLED`       | No            | No           | Yes     |
| `SHADOW_VALIDATE`| No            | No*          | No      |
| `REQUIRED`       | Yes (on success) | Yes (if invalid) | No  |

*SHADOW_VALIDATE reports would-block/would-allow but never blocks runtime.

## Candidate Binding

The Entry Gate binds a signed verdict to a candidate. Binding checks:

1. candidate_id matches verdict.
2. symbol matches verdict.
3. symbol is in locked Final30.
4. run_id/session_id/cycle_id match fact packet.
5. fact_id/fact_hash match.
6. final30_lock_id and the full Final30 list match the immutable fact packet.
7. strategy, direction, entry reference, target, quantity ceiling, and stop-loss
   boundary match the signed verdict.
8. PAPER/live safety flags are explicitly present and locked safe.

## Signed Verdict Consumption

- `REQUIRED` mode validates the signed verdict through a 16-step pipeline.
- Nonce is consumed only after all validation checks pass.
- `SHADOW_VALIDATE` and `DISABLED` never consume nonce.
- Replay protection: consumed nonce hash is rejected on subsequent checks.

## Nonce Consume-on-Accept

Nonce consumption happens atomically via the NonceLedger (file-locked JSON). Steps:

1. All validation checks pass (signature, hash, timestamp, binding, quorum).
2. `ledger.consume_nonce()` is called.
3. If already consumed, `REQUIRED` mode blocks; `SHADOW_VALIDATE` reports warning.

## Replay Rejection

- Nonce ledger persists consumed hashes to `data/paperclip_protocol/nonce_ledger.json`.
- A consumed nonce hash cannot be reused even across process restarts.
- Each verdict must have a fresh, unconsumed nonce.

## Legacy 41 Isolation

Old Paperclip UI agents (approximately 41 records) remain:

- `IGNORED_FOR_RUNTIME_AUTHORITY`
- Not deleted, not mutated, not queried for authority.
- Cannot vote, satisfy quorum, or appear in blocking/veto lists.
- Dashboard shows only 14 CP2 canonical agents; legacy agents are collapsed.

## What CP4 Changes

- **Created**: `app/paperclip_entry_gate.py` — Entry gate decision object and gate logic.
- **Created**: `app/paperclip_entry_verdict.py` — Entry verdict intent constants and builder.
- **Created**: `app/paperclip_entry_gate_store.py` — Gate artifact store under `data/paperclip_entry_gate/`.
- **Created**: `scripts/paperclip_entry_gate_check_once.py` — CLI proof tool.
- **Created**: `docs/PAPERCLIP_ENTRY_GATE_CP4.md` — This documentation.
- **Modified**: `app/paperclip_verdict_protocol.py` — Added CP4 gate protocol version and entry gate scope constant.
- **Modified**: `app/paperclip_verdict_validator.py` — Added `validate_entry_gate_verdict()` for entry-gate-specific validation.
- **Modified**: `app/paperclip_dashboard.py` — Added CP4 display-only section.

## What CP4 Does NOT Change

- No production runtime authority enabled.
- No orders placed (paper or live).
- No Dhan provider called.
- No runtime session started or stopped.
- No Paperclip DB mutated.
- No old 41 agents deleted.
- No paper_broker/risk_engine/position_manager modified.
- No exit path changed.
- No halt path changed.
- No agent_bridge modified (gate can be added as default-disabled hook in CP5).
- No `.env` read or credentials printed.
- No commit or tag made.

## Files

### Created
- `app/paperclip_entry_gate.py` — Entry gate logic
- `app/paperclip_entry_verdict.py` — Entry verdict intents
- `app/paperclip_entry_gate_store.py` — Entry gate artifact store
- `scripts/paperclip_entry_gate_check_once.py` — CLI
- `docs/PAPERCLIP_ENTRY_GATE_CP4.md` — Documentation
- `tests/test_paperclip_entry_verdict.py`
- `tests/test_paperclip_entry_gate.py`
- `tests/test_paperclip_entry_gate_store.py`
- `tests/test_paperclip_entry_gate_cli.py`
- `tests/test_paperclip_entry_gate_integration.py`

### Modified
- `app/paperclip_verdict_protocol.py` — CP4 gate protocol constant
- `app/paperclip_verdict_validator.py` — Entry gate validation function
- `app/paperclip_dashboard.py` — CP4 section

## Architecture

### Entry Gate Decision Flow

```
signed verdict envelope
  → GateMode.DISABLED: allow immediately, no checks
  → GateMode.SHADOW_VALIDATE: validate, report would-block/would-allow, no consume
  → GateMode.REQUIRED: full 16-step check, consume nonce on success, block on failure
```

### Validation Steps (REQUIRED Mode)

1. Required envelope and immutable binding context are present.
2. Protocol is exactly `cp4-v1`, scope is `["PAPER_ENTRY_GATE"]`, and intent is
   strict `ENTER_SHADOW` with `shadow_only=true`.
3. Action effect permits paper entry.
4. Fact hash, IDs, session scope, Final30 lock, and Final30 list match.
5. Full candidate terms match; quantity cannot increase and stop-loss cannot widen.
6. PAPER/live safety flags are explicitly safe.
7. Timestamps and nonce integrity are valid.
8. Signed payload hash and fixture signature verify.
9. Votes and blocking/veto lists contain exactly the canonical 14-agent council.
10. Nonce is consumed atomically only after every preceding check succeeds.

## Next Checkpoints

- **CP5**: Agent Bridge Entry Gate Hook — minimally invasive, default-disabled gate
  hook in `agent_bridge.py` that checks gate before broker path.
- **CP6**: Entry Gate Policy Configuration — runtime-configurable gate mode.
- **CP7**: Entry Gate Metrics and Alerting — observe gate behavior.
- **CP8**: Full Paperclip Runtime Authority — gate becomes mandatory.
- **CP9**: Legacy 41 DB cleanup — backup → read-only → quarantine → delete.

## Safety

```
CP4_ENTRY_GATE_FOUNDATION_READY
```
