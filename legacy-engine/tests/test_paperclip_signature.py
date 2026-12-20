from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.paperclip_signature import (
    FixtureHmacSigner,
    FixtureHmacVerifier,
    build_canonical_signing_payload,
    compute_signing_hash,
    FIXTURE_KEY_ID,
    FIXTURE_ALGORITHM,
    FIXTURE_SIGNER_ID,
)


def test_signer_and_verifier_accept_valid():
    signer = FixtureHmacSigner()
    verifier = FixtureHmacVerifier()
    payload = {"action": "ENTER_SHADOW", "fact_hash": "abc123", "nonce": "test"}
    sig = signer.sign(payload)
    assert verifier.verify(payload, sig) is True


def test_tampered_payload_fails_verification():
    signer = FixtureHmacSigner()
    verifier = FixtureHmacVerifier()
    payload = {"action": "ENTER_SHADOW", "fact_hash": "abc123"}
    sig = signer.sign(payload)
    tampered = {"action": "ENTER_SHADOW", "fact_hash": "tampered"}
    assert verifier.verify(tampered, sig) is False


def test_wrong_key_fails_verification():
    signer = FixtureHmacSigner(b"key-one")
    verifier = FixtureHmacVerifier(b"key-two")
    payload = {"action": "ENTER_SHADOW"}
    sig = signer.sign(payload)
    assert verifier.verify(payload, sig) is False


def test_missing_signature_rejected():
    verifier = FixtureHmacVerifier()
    payload = {"action": "ENTER_SHADOW"}
    assert verifier.verify(payload, "") is False


def test_canonical_payload_deterministic():
    p1 = {"a": 1, "b": 2}
    p2 = {"b": 2, "a": 1}
    data1 = build_canonical_signing_payload(p1)
    data2 = build_canonical_signing_payload(p2)
    assert data1 == data2


def test_canonical_payload_differs():
    p1 = {"a": 1}
    p2 = {"a": 2}
    assert build_canonical_signing_payload(p1) != build_canonical_signing_payload(p2)


def test_signing_hash_deterministic():
    payload = {"action": "ENTER_SHADOW", "fact_hash": "abc"}
    h1 = compute_signing_hash(payload)
    h2 = compute_signing_hash(payload)
    assert h1 == h2


def test_signing_hash_changes_with_payload():
    p1 = compute_signing_hash({"action": "ENTER_SHADOW"})
    p2 = compute_signing_hash({"action": "NO_TRADE_SHADOW"})
    assert p1 != p2


def test_signer_metadata():
    signer = FixtureHmacSigner()
    assert signer.key_id() == FIXTURE_KEY_ID
    assert signer.algorithm() == FIXTURE_ALGORITHM
    assert signer.signer_id() == FIXTURE_SIGNER_ID


def test_verifier_metadata():
    verifier = FixtureHmacVerifier()
    assert verifier.key_id() == FIXTURE_KEY_ID
    assert verifier.algorithm() == FIXTURE_ALGORITHM


def test_signature_not_stored_in_canonical_payload():
    payload = {"action": "ENTER_SHADOW", "signature": "should-be-excluded", "signed_payload_hash": "also-excluded"}
    data = build_canonical_signing_payload(payload)
    assert b"should-be-excluded" not in data
    assert b"signature" not in data
    assert b"also-excluded" not in data


def test_signing_hash_excludes_signature():
    payload = {"action": "ENTER_SHADOW", "signature": "anything", "signed_payload_hash": "also-excluded"}
    h1 = compute_signing_hash(payload)
    h2 = compute_signing_hash({"action": "ENTER_SHADOW"})
    assert h1 == h2


def test_signing_hash_includes_agent_votes():
    payload = {"action": "ENTER_SHADOW", "agent_votes": [{"agent_id": "test"}]}
    h1 = compute_signing_hash(payload)
    h2 = compute_signing_hash({"action": "ENTER_SHADOW"})
    assert h1 != h2
