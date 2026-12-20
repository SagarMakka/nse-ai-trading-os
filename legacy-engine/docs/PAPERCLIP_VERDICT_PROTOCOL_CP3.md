# CP3 — Paperclip Signed Shadow Verdict Protocol + Nonce Validation Layer

## Purpose

CP3 adds a secure verdict protocol layer for Paperclip shadow verdicts. It
provides signed, scoped, nonce-protected verdict envelopes with a validation
pipeline — all in strict shadow mode.

CP3 is **protocol proof and validator foundation only**. No entry enforcement,
no order path change, no exit path change, no halt path change.

## Why Hash Alone Is Insufficient

A content hash proves integrity (data has not changed), but it does not prove
origin (who created it) or provide replay protection.

| Property | Content Hash | Signature/MAC | Nonce |
|----------|-------------|---------------|-------|
| Integrity | ✅ | ✅ (included) | ❌ |
| Origin authentication | ❌ | ✅ | ❌ |
| Replay protection | ❌ | ❌ | ✅ |

CP3 combines all three:

- `fact_hash` / `verdict_hash` — content integrity
- `signature` — origin authentication (fixture HMAC-SHA256)
- `capability_nonce` — single-use replay protection

## Fixture HMAC-SHA256

CP3 uses Python standard library `hmac` with SHA-256 for fixture signing.

```text
signature = HMAC-SHA256(key, canonical_signing_payload)
```

The fixture key is a fixed test-only value:

```text
cp3-fixture-signing-key-do-not-use-in-production
```

This is **not production security**. Fixture HMAC proves:

- Protocol shape works end-to-end
- Tampering is detectable
- Replay protection is functional
- Canonical JSON payload hashing is deterministic

Production signing requires protected key provisioning (CP4/CP5).

## Canonical JSON Payload

The signing payload is canonical JSON:

```text
sort_keys=True
separators=(",", ":")
UTF-8
```

All fields except the circular `signature` and `signed_payload_hash` fields are
included in the canonical payload. Full `agent_votes` are signed; their compact
hash list remains an additional consistency check.
This makes the payload hash deterministic: same data = same payload hash.

## Signed Verdict Envelope

The envelope wraps a CP2 shadow verdict with these additional fields:

| Field | Purpose |
|-------|---------|
| `protocol_schema_version` | Schema version |
| `protocol_version` | Protocol version (`cp3-v1`) |
| `signed_payload_hash` | SHA-256 of canonical payload |
| `signature_algorithm` | `HMAC-SHA256` |
| `signature_key_id` | Fixture key identifier |
| `signature` | HMAC-SHA256 hex digest |
| `signer_id` | Fixture signer identity |
| `capability_nonce` | Single-use nonce (raw, for verification) |
| `nonce_hash` | SHA-256 of nonce (for ledger) |
| `monotonic_sequence` | Millisecond timestamp for ordering |
| `agent_vote_hashes` | Per-vote hashes for vote integrity |

## Nonce and Replay Protection

- Nonces are 32 bytes of `os.urandom`, hex-encoded.
- The ledger stores only `nonce_hash` (never the raw nonce value).
- Each nonce is bound to `run_id`, `session_id`, `cycle_id`, `fact_hash`, `action_scope`.
- Expired nonces (TTL: 60 minutes) are rejected.
- Consumed nonces are rejected (single-use).
- Replayed nonces are rejected.

## Validation Order

The validator follows strict ordering:

1. Schema check
2. Required fields present
3. `action_scope == ["SHADOW_ONLY"]`
4. `shadow_only` is `true`
5. `action_effect == "NONE"`
6. Action is shadow/report-only
7. Manifest and council versions allowed
8. `fact_id`/`fact_hash` match expected fact packet (if provided)
9. `final30_lock_id` matches expected (if provided)
10. Verdict timestamps valid (not yet valid / expired)
11. Nonce exists, not expired, not consumed, correct scope
12. Signed payload hash matches canonical payload
13. Signature verifies
14. Agent vote hashes match included votes (if available)
15. Legacy/unknown agents absent from votes

Validation does **not consume** the nonce by default. Call with `consume=True`
to consume.

## Why CP3 Is Still Shadow-Only

- No Entry Committee enforcement
- No order execution path change
- No exit execution path change
- No halt execution path change
- No runtime authority change
- No Paperclip DB mutation

## What CP3 Does Not Change

| Aspect | Not Changed |
|--------|-------------|
| Order execution path | ❌ Not touched |
| Exit execution path | ❌ Not touched |
| Kill-switch enforcement | ❌ Not touched |
| Risk engine behavior | ❌ Not touched |
| Paper broker behavior | ❌ Not touched |
| Position manager behavior | ❌ Not touched |
| Agent bridge behavior | ❌ Not touched |
| Dhan integration | ❌ Not touched |
| .env or credentials | ❌ Not read/printed |
| Paperclip DB | ❌ Not mutated |
| Old 41 agents | ❌ Not deleted |

## Legacy 41 Isolation

The old 41 Paperclip UI agents remain:

- Preserved (not deleted)
- `IGNORED_FOR_RUNTIME_AUTHORITY`
- Hidden/collapsed from primary dashboard
- Cannot vote in CP2 council
- Not counted in CP2 quorum
- Rejected if found in agent votes by CP3 validator

## Next Checkpoints

- **CP4**: Entry Committee shadow enforcement hardening with signed verdict consumption
- **CP5**: Non-bypassable Paperclip Agent OS safety kernels
- **CP6-CP8**: Additional enforcement and reporting
- **CP9**: Safe Paperclip DB cleanup

## File Reference

| File | Purpose |
|------|---------|
| `app/paperclip_signature.py` | Fixture HMAC signer/verifier |
| `app/paperclip_nonce_ledger.py` | Nonce generation and ledger |
| `app/paperclip_verdict_protocol.py` | Signed verdict envelope |
| `app/paperclip_verdict_validator.py` | Validation pipeline |
| `scripts/paperclip_validate_shadow_verdict_once.py` | Validator CLI |
| `app/paperclip_shadow_store.py` | Protocol artifact store |
| `app/paperclip_dashboard.py` | CP3 dashboard section |
| `docs/PAPERCLIP_VERDICT_PROTOCOL_CP3.md` | This document |
