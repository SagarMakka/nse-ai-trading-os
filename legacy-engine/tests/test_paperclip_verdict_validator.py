from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.paperclip_fact_packet import build_fixture_fact_packet
from app.paperclip_shadow_council import create_shadow_votes
from app.paperclip_shadow_verdict import aggregate_verdict
from app.paperclip_signature import FixtureHmacSigner
from app.paperclip_nonce_ledger import NonceLedger
from app.paperclip_verdict_protocol import build_signed_verdict
from app.paperclip_verdict_validator import (
    validate_signed_verdict,
    ValidationResult,
)


def _build_signed_fixture() -> tuple[dict, dict, NonceLedger]:
    packet = build_fixture_fact_packet()
    votes = create_shadow_votes(packet)
    verdict = aggregate_verdict(packet, votes)
    signer = FixtureHmacSigner()
    ledger = NonceLedger()
    signed = build_signed_verdict(verdict, packet, signer=signer, ledger=ledger)
    return signed, packet, ledger


def test_validator_accepts_valid_signed_shadow_verdict():
    signed, packet, ledger = _build_signed_fixture()
    result = validate_signed_verdict(
        signed, ledger=ledger, expected_fact_packet=packet,
    )
    assert result.valid is True
    assert result.status == "ACCEPTED_SHADOW"


def test_validator_rejects_non_shadow_action():
    signed, packet, ledger = _build_signed_fixture()
    signed["action"] = "ENTER_LIVE"
    result = validate_signed_verdict(
        signed, ledger=ledger, expected_fact_packet=packet,
    )
    assert result.valid is False
    assert result.status == "REJECTED"


def test_validator_rejects_action_effect_not_none():
    signed, packet, ledger = _build_signed_fixture()
    signed["action_effect"] = "EXECUTE"
    result = validate_signed_verdict(
        signed, ledger=ledger, expected_fact_packet=packet,
    )
    assert result.valid is False


def test_validator_rejects_shadow_only_false():
    signed, packet, ledger = _build_signed_fixture()
    signed["shadow_only"] = False
    result = validate_signed_verdict(
        signed, ledger=ledger, expected_fact_packet=packet,
    )
    assert result.valid is False


def test_validator_rejects_truthy_non_boolean_shadow_only():
    signed, packet, ledger = _build_signed_fixture()
    signed["shadow_only"] = "true"
    result = validate_signed_verdict(signed, ledger=ledger, expected_fact_packet=packet)
    assert result.valid is False


def test_validator_rejects_wrong_action_scope():
    signed, packet, ledger = _build_signed_fixture()
    signed["action_scope"] = ["LIVE"]
    result = validate_signed_verdict(
        signed, ledger=ledger, expected_fact_packet=packet,
    )
    assert result.valid is False


def test_validator_rejects_non_list_action_scope_without_crashing():
    signed, packet, ledger = _build_signed_fixture()
    signed["action_scope"] = "SHADOW_ONLY"
    result = validate_signed_verdict(signed, ledger=ledger, expected_fact_packet=packet)
    assert result.valid is False


def test_validator_rejects_expired_verdict():
    signed, packet, ledger = _build_signed_fixture()
    signed["verdict_expires_at_ist"] = "2000-01-01T00:00:00+05:30"
    result = validate_signed_verdict(
        signed, ledger=ledger, expected_fact_packet=packet,
    )
    assert result.valid is False


def test_validator_rejects_naive_and_reversed_verdict_timestamps():
    signed, packet, ledger = _build_signed_fixture()
    signed["verdict_issued_at_ist"] = "2026-01-01T00:00:00"
    result = validate_signed_verdict(signed, ledger=ledger, expected_fact_packet=packet)
    assert result.valid is False

    signed, packet, ledger = _build_signed_fixture()
    signed["verdict_expires_at_ist"] = signed["verdict_issued_at_ist"]
    result = validate_signed_verdict(signed, ledger=ledger, expected_fact_packet=packet)
    assert result.valid is False


def test_validator_rejects_fact_hash_mismatch():
    signed, packet, ledger = _build_signed_fixture()
    other_packet = build_fixture_fact_packet("different-seed")
    result = validate_signed_verdict(
        signed, ledger=ledger, expected_fact_packet=other_packet,
    )
    assert result.valid is False


def test_validator_rejects_manifest_version_mismatch():
    signed, packet, ledger = _build_signed_fixture()
    signed["manifest_version"] = "99"
    result = validate_signed_verdict(
        signed, ledger=ledger, expected_fact_packet=packet,
    )
    assert result.valid is False


def test_validator_rejects_council_version_mismatch():
    signed, packet, ledger = _build_signed_fixture()
    signed["council_version"] = "99"
    result = validate_signed_verdict(
        signed, ledger=ledger, expected_fact_packet=packet,
    )
    assert result.valid is False


def test_validator_rejects_tampered_signature():
    signed, packet, ledger = _build_signed_fixture()
    signed["signature"] = "tampered"
    result = validate_signed_verdict(
        signed, ledger=ledger, expected_fact_packet=packet,
    )
    assert result.valid is False


def test_validator_rejects_nonce_hash_not_derived_from_raw_nonce():
    signed, packet, ledger = _build_signed_fixture()
    signed["capability_nonce"] = "0" * 64
    result = validate_signed_verdict(signed, ledger=ledger, expected_fact_packet=packet)
    assert result.valid is False


def test_validator_rejects_mismatched_signature_metadata():
    signed, packet, ledger = _build_signed_fixture()
    signed["signature_algorithm"] = "UNSUPPORTED"
    result = validate_signed_verdict(signed, ledger=ledger, expected_fact_packet=packet)
    assert result.valid is False

    signed, packet, ledger = _build_signed_fixture()
    signed["signature_key_id"] = "unknown-key"
    result = validate_signed_verdict(signed, ledger=ledger, expected_fact_packet=packet)
    assert result.valid is False


def test_validator_rejects_missing_signature():
    signed, packet, ledger = _build_signed_fixture()
    signed["signature"] = ""
    result = validate_signed_verdict(
        signed, ledger=ledger, expected_fact_packet=packet,
    )
    assert result.valid is False


def test_validator_does_not_consume_nonce_by_default():
    signed, packet, ledger = _build_signed_fixture()
    result = validate_signed_verdict(
        signed, ledger=ledger, expected_fact_packet=packet, consume=False,
    )
    assert result.valid is True
    assert ledger.is_consumed(signed["nonce_hash"]) is False


def test_validator_consumes_nonce_when_requested():
    signed, packet, ledger = _build_signed_fixture()
    result = validate_signed_verdict(
        signed, ledger=ledger, expected_fact_packet=packet, consume=True,
    )
    assert result.valid is True
    assert ledger.is_consumed(signed["nonce_hash"]) is True


def test_validator_rejects_second_consume():
    signed, packet, ledger = _build_signed_fixture()
    result1 = validate_signed_verdict(
        signed, ledger=ledger, expected_fact_packet=packet, consume=True,
    )
    assert result1.valid is True
    ledger._load()
    result2 = validate_signed_verdict(
        signed, ledger=ledger, expected_fact_packet=packet, consume=True,
    )
    assert result2.valid is False


def test_validator_rejects_legacy_agent_in_votes():
    signed, packet, ledger = _build_signed_fixture()
    signed["agent_votes"] = [{"agent_id": "legacy_old_ui_agent", "vote": "APPROVE", "confidence": 1.0}]
    result = validate_signed_verdict(
        signed, ledger=ledger, expected_fact_packet=packet,
    )
    assert result.valid is False


def test_validator_rejects_tampered_full_vote_even_if_compact_fields_unchanged():
    signed, packet, ledger = _build_signed_fixture()
    signed["agent_votes"][0]["reason_codes"] = ["TAMPERED"]
    result = validate_signed_verdict(signed, ledger=ledger, expected_fact_packet=packet)
    assert result.valid is False


def test_validator_rejects_duplicate_and_non_shadow_votes():
    signed, packet, ledger = _build_signed_fixture()
    signed["agent_votes"].append(dict(signed["agent_votes"][0]))
    result = validate_signed_verdict(signed, ledger=ledger, expected_fact_packet=packet)
    assert result.valid is False

    signed, packet, ledger = _build_signed_fixture()
    signed["agent_votes"].pop()
    signed["agent_vote_hashes"].pop()
    result = validate_signed_verdict(signed, ledger=ledger, expected_fact_packet=packet)
    assert result.valid is False

    signed, packet, ledger = _build_signed_fixture()
    signed["agent_votes"][0]["shadow_only"] = "true"
    result = validate_signed_verdict(signed, ledger=ledger, expected_fact_packet=packet)
    assert result.valid is False


def test_validator_rejects_empty_envelope():
    result = validate_signed_verdict({})
    assert result.valid is False


def test_validator_rejects_missing_required_fields():
    result = validate_signed_verdict({"protocol_schema_version": "1.0"})
    assert result.valid is False


def test_validation_result_to_dict():
    result = ValidationResult()
    d = result.to_dict()
    assert "valid" in d
    assert "status" in d
    assert "reason_codes" in d
    assert "warnings" in d
    assert "blockers" in d


def test_validation_result_fact_hash():
    signed, packet, ledger = _build_signed_fixture()
    result = validate_signed_verdict(
        signed, ledger=ledger, expected_fact_packet=packet,
    )
    assert result.fact_hash == packet["fact_hash"]


def test_validation_result_nonce_hash():
    signed, packet, ledger = _build_signed_fixture()
    result = validate_signed_verdict(
        signed, ledger=ledger, expected_fact_packet=packet,
    )
    assert result.nonce_hash == signed["nonce_hash"]
