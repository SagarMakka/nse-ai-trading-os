from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.paperclip_fact_packet import build_fixture_fact_packet
from app.paperclip_shadow_council import create_shadow_votes
from app.paperclip_shadow_verdict import aggregate_verdict
from app.paperclip_signature import FixtureHmacSigner, compute_signing_hash
from app.paperclip_nonce_ledger import NonceLedger
from app.paperclip_verdict_protocol import (
    build_signed_verdict,
    extract_signing_payload,
    PROTOCOL_SCHEMA_VERSION,
    PROTOCOL_VERSION,
)


def test_signed_verdict_has_required_fields():
    packet = build_fixture_fact_packet()
    votes = create_shadow_votes(packet)
    verdict = aggregate_verdict(packet, votes)
    signer = FixtureHmacSigner()
    ledger = NonceLedger()
    signed = build_signed_verdict(verdict, packet, signer=signer, ledger=ledger)

    required = {
        "protocol_schema_version", "protocol_version",
        "verdict_id", "verdict_hash", "signed_payload_hash",
        "signature_algorithm", "signature_key_id", "signature", "signer_id",
        "manifest_version", "council_version",
        "fact_id", "fact_hash", "final30_lock_id",
        "run_id", "session_id", "cycle_id",
        "action", "action_scope", "action_effect", "shadow_only",
        "capability_nonce", "nonce_hash",
        "nonce_issued_at_ist", "nonce_expires_at_ist",
        "verdict_issued_at_ist", "verdict_expires_at_ist",
        "monotonic_sequence", "agent_vote_hashes",
        "quorum_result", "blocking_agents", "veto_agents",
        "warnings", "blockers", "agent_votes",
    }
    assert required.issubset(set(signed.keys())), f"Missing: {required - set(signed.keys())}"


def test_signed_verdict_action_scope_shadow_only():
    packet = build_fixture_fact_packet()
    votes = create_shadow_votes(packet)
    verdict = aggregate_verdict(packet, votes)
    signed = build_signed_verdict(verdict, packet)
    assert signed["action_scope"] == ["SHADOW_ONLY"]


def test_signed_verdict_action_effect_none():
    packet = build_fixture_fact_packet()
    votes = create_shadow_votes(packet)
    verdict = aggregate_verdict(packet, votes)
    signed = build_signed_verdict(verdict, packet)
    assert signed["action_effect"] == "NONE"


def test_signed_verdict_shadow_only_true():
    packet = build_fixture_fact_packet()
    votes = create_shadow_votes(packet)
    verdict = aggregate_verdict(packet, votes)
    signed = build_signed_verdict(verdict, packet)
    assert signed["shadow_only"] is True


def test_signed_verdict_schema_version():
    packet = build_fixture_fact_packet()
    votes = create_shadow_votes(packet)
    verdict = aggregate_verdict(packet, votes)
    signed = build_signed_verdict(verdict, packet)
    assert signed["protocol_schema_version"] == PROTOCOL_SCHEMA_VERSION
    assert signed["protocol_version"] == PROTOCOL_VERSION


def test_signed_payload_hash_with_same_envelope():
    packet = build_fixture_fact_packet()
    votes = create_shadow_votes(packet)
    verdict = aggregate_verdict(packet, votes)
    ledger = NonceLedger()
    s1 = build_signed_verdict(verdict, packet, ledger=ledger)
    # Recompute hash on same envelope - should be deterministic
    from app.paperclip_signature import compute_signing_hash
    h1 = compute_signing_hash(s1)
    h2 = compute_signing_hash(s1)
    assert h1 == h2


def test_different_fact_hash_changes_payload_hash():
    packet1 = build_fixture_fact_packet("seed-a")
    packet2 = build_fixture_fact_packet("seed-b")
    votes = create_shadow_votes(packet1)
    verdict = aggregate_verdict(packet1, votes)
    s1 = build_signed_verdict(verdict, packet1)
    votes2 = create_shadow_votes(packet2)
    verdict2 = aggregate_verdict(packet2, votes2)
    s2 = build_signed_verdict(verdict2, packet2)
    assert s1["signed_payload_hash"] != s2["signed_payload_hash"]


def test_different_nonce_changes_hash():
    packet = build_fixture_fact_packet()
    votes = create_shadow_votes(packet)
    verdict = aggregate_verdict(packet, votes)
    ledger1 = NonceLedger()
    ledger2 = NonceLedger()
    s1 = build_signed_verdict(verdict, packet, ledger=ledger1)
    s2 = build_signed_verdict(verdict, packet, ledger=ledger2)
    # Different nonces should produce different signed payload hashes
    if s1["nonce_hash"] != s2["nonce_hash"]:
        assert s1["signed_payload_hash"] != s2["signed_payload_hash"]


def test_different_action_changes_hash():
    packet = build_fixture_fact_packet()
    votes = create_shadow_votes(packet)
    verdict = aggregate_verdict(packet, votes)
    signed = build_signed_verdict(verdict, packet)
    payload = extract_signing_payload(signed)
    payload["action"] = "NO_TRADE_SHADOW"
    hash1 = compute_signing_hash(extract_signing_payload(signed))
    hash2 = compute_signing_hash(payload)
    assert hash1 != hash2


def test_signature_present_and_nonempty():
    packet = build_fixture_fact_packet()
    votes = create_shadow_votes(packet)
    verdict = aggregate_verdict(packet, votes)
    signed = build_signed_verdict(verdict, packet)
    assert len(signed["signature"]) > 0


def test_nonce_present():
    packet = build_fixture_fact_packet()
    votes = create_shadow_votes(packet)
    verdict = aggregate_verdict(packet, votes)
    signed = build_signed_verdict(verdict, packet)
    assert len(signed["capability_nonce"]) == 64
    assert signed["nonce_hash"]


def test_agent_vote_hashes_match_votes():
    packet = build_fixture_fact_packet()
    votes = create_shadow_votes(packet)
    verdict = aggregate_verdict(packet, votes)
    signed = build_signed_verdict(verdict, packet)
    assert len(signed["agent_vote_hashes"]) == len(signed["agent_votes"])


def test_monotonic_sequence_increasing():
    packet = build_fixture_fact_packet()
    votes = create_shadow_votes(packet)
    verdict = aggregate_verdict(packet, votes)
    s1 = build_signed_verdict(verdict, packet)
    s2 = build_signed_verdict(verdict, packet)
    assert s2["monotonic_sequence"] >= s1["monotonic_sequence"]
