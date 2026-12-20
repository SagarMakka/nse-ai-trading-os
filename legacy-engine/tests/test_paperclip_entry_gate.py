from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.paperclip_entry_gate import (
    GateMode,
    DEFAULT_GATE_MODE,
    check_entry_gate,
    GateDecision,
    STATUS_DISABLED_ALLOWED,
    STATUS_SHADOW_WOULD_ALLOW,
    STATUS_SHADOW_WOULD_BLOCK,
    STATUS_REQUIRED_ALLOWED,
    STATUS_REQUIRED_BLOCKED,
)
from app.paperclip_entry_verdict import (
    build_fixture_entry_verdict,
    build_fixture_candidate,
    build_entry_verdict_from_shadow,
    ENTRY_ACTION_SCOPE,
    ENTRY_ACTION_EFFECT_ALLOW,
    ENTRY_ACTION_EFFECT_BLOCK,
)
from app.paperclip_fact_packet import build_fixture_fact_packet, compute_fact_hash
from app.paperclip_shadow_council import create_shadow_votes
from app.paperclip_shadow_verdict import aggregate_verdict
from app.paperclip_signature import FixtureHmacSigner, FixtureHmacVerifier, compute_signing_hash
from app.paperclip_nonce_ledger import NonceLedger
from app.paperclip_verdict_protocol import build_signed_verdict


def _build_signed_entry_envelope(
    seed: str = "cp4-test-001",
    action_effect: str = "ALLOW_PAPER_ENTRY",
) -> tuple[dict, dict, dict, NonceLedger]:
    fact_packet = build_fixture_fact_packet(seed)
    fact_packet["allowed_action_scope"] = list(ENTRY_ACTION_SCOPE)
    fact_packet["fact_hash"] = compute_fact_hash(fact_packet)
    votes = create_shadow_votes(fact_packet)
    verdict = aggregate_verdict(fact_packet, votes)
    verdict["action"] = "ENTER_SHADOW"
    verdict["action_effect"] = "NONE"

    candidate = build_fixture_candidate()
    candidate["fact_id"] = fact_packet["fact_id"]
    candidate["fact_hash"] = fact_packet["fact_hash"]
    candidate["run_id"] = fact_packet["run_id"]
    candidate["session_id"] = fact_packet["session_id"]
    candidate["cycle_id"] = fact_packet["cycle_id"]
    candidate["final30_lock_id"] = fact_packet["final30_lock_id"]

    entry = build_entry_verdict_from_shadow(verdict, candidate)
    for field in (
        "candidate_id", "symbol", "strategy_id", "direction",
        "entry_price_reference", "quantity", "stop_loss", "target",
    ):
        verdict[field] = entry.get(field)
    verdict["action_effect"] = action_effect
    verdict["action_scope"] = list(ENTRY_ACTION_SCOPE)

    signer = FixtureHmacSigner()
    ledger = NonceLedger()
    signed = build_signed_verdict(verdict, fact_packet, signer=signer, ledger=ledger)
    return signed, fact_packet, candidate, ledger


def _resign(envelope: dict) -> None:
    signer = FixtureHmacSigner()
    envelope["signed_payload_hash"] = compute_signing_hash(envelope)
    envelope["signature"] = signer.sign(envelope)


def test_gate_mode_values():
    assert GateMode.DISABLED.value == "DISABLED"
    assert GateMode.SHADOW_VALIDATE.value == "SHADOW_VALIDATE"
    assert GateMode.REQUIRED.value == "REQUIRED"


def test_default_mode_is_disabled():
    assert DEFAULT_GATE_MODE == GateMode.DISABLED


def test_disabled_mode_allows_without_checks():
    signed, fact_packet, candidate, ledger = _build_signed_entry_envelope()
    result = check_entry_gate(signed, mode=GateMode.DISABLED)
    assert result.allowed is True
    assert result.status == STATUS_DISABLED_ALLOWED
    assert result.consumed_nonce is False


def test_disabled_mode_does_not_consume_nonce():
    signed, fact_packet, candidate, ledger = _build_signed_entry_envelope()
    nonce_hash = signed.get("nonce_hash", "")
    result = check_entry_gate(signed, mode=GateMode.DISABLED)
    assert result.allowed is True
    assert ledger.is_consumed(nonce_hash) is False


def test_shadow_validate_accepts_valid_verdict():
    signed, fact_packet, candidate, ledger = _build_signed_entry_envelope()
    verifier = FixtureHmacVerifier()
    result = check_entry_gate(
        signed, fact_packet=fact_packet, candidate=candidate,
        final30_symbols=fact_packet.get("final30_symbols", []),
        mode=GateMode.SHADOW_VALIDATE, verifier=verifier, ledger=ledger,
    )
    assert result.allowed is True
    assert result.status == STATUS_SHADOW_WOULD_ALLOW
    assert result.consumed_nonce is False


def test_shadow_validate_does_not_consume_nonce():
    signed, fact_packet, candidate, ledger = _build_signed_entry_envelope()
    verifier = FixtureHmacVerifier()
    nonce_hash = signed.get("nonce_hash", "")
    result = check_entry_gate(
        signed, fact_packet=fact_packet, candidate=candidate,
        final30_symbols=fact_packet.get("final30_symbols", []),
        mode=GateMode.SHADOW_VALIDATE, verifier=verifier, ledger=ledger,
    )
    assert result.allowed is True
    assert ledger.is_consumed(nonce_hash) is False


def test_required_accepts_valid_verdict():
    signed, fact_packet, candidate, ledger = _build_signed_entry_envelope()
    verifier = FixtureHmacVerifier()
    result = check_entry_gate(
        signed, fact_packet=fact_packet, candidate=candidate,
        final30_symbols=fact_packet.get("final30_symbols", []),
        mode=GateMode.REQUIRED, verifier=verifier, ledger=ledger,
    )
    assert result.allowed is True
    assert result.status == STATUS_REQUIRED_ALLOWED
    assert result.consumed_nonce is True


def test_required_consumes_nonce_once():
    signed, fact_packet, candidate, ledger = _build_signed_entry_envelope()
    verifier = FixtureHmacVerifier()
    nonce_hash = signed.get("nonce_hash", "")
    result = check_entry_gate(
        signed, fact_packet=fact_packet, candidate=candidate,
        final30_symbols=fact_packet.get("final30_symbols", []),
        mode=GateMode.REQUIRED, verifier=verifier, ledger=ledger,
    )
    assert result.allowed is True
    assert ledger.is_consumed(nonce_hash) is True


def test_required_rejects_second_consume():
    signed, fact_packet, candidate, ledger = _build_signed_entry_envelope()
    verifier = FixtureHmacVerifier()
    result1 = check_entry_gate(
        signed, fact_packet=fact_packet, candidate=candidate,
        final30_symbols=fact_packet.get("final30_symbols", []),
        mode=GateMode.REQUIRED, verifier=verifier, ledger=ledger,
    )
    assert result1.allowed is True

    ledger._load()
    result2 = check_entry_gate(
        signed, fact_packet=fact_packet, candidate=candidate,
        final30_symbols=fact_packet.get("final30_symbols", []),
        mode=GateMode.REQUIRED, verifier=verifier, ledger=ledger,
    )
    assert result2.allowed is False
    assert result2.status == STATUS_REQUIRED_BLOCKED


def test_required_rejects_missing_envelope():
    verifier = FixtureHmacVerifier()
    ledger = NonceLedger()
    result = check_entry_gate(
        {}, mode=GateMode.REQUIRED, verifier=verifier, ledger=ledger,
    )
    assert result.allowed is False

    assert result.status == STATUS_REQUIRED_BLOCKED


def test_required_rejects_wrong_action_scope():
    signed, fact_packet, candidate, ledger = _build_signed_entry_envelope()
    verifier = FixtureHmacVerifier()
    signed["action_scope"] = ["SHADOW_ONLY"]
    envelope_hash = compute_signing_hash(signed)
    signed["signed_payload_hash"] = envelope_hash
    signed["signature"] = verifier._sign(signed) if hasattr(verifier, '_sign') else FixtureHmacSigner().sign(signed)
    result = check_entry_gate(
        signed, fact_packet=fact_packet, candidate=candidate,
        final30_symbols=fact_packet.get("final30_symbols", []),
        mode=GateMode.REQUIRED, verifier=verifier, ledger=ledger,
    )
    assert result.allowed is False
    assert result.status == STATUS_REQUIRED_BLOCKED


def test_required_rejects_block_action_effect():
    signed, fact_packet, candidate, ledger = _build_signed_entry_envelope(
        action_effect="BLOCK_PAPER_ENTRY"
    )
    verifier = FixtureHmacVerifier()
    result = check_entry_gate(
        signed, fact_packet=fact_packet, candidate=candidate,
        final30_symbols=fact_packet.get("final30_symbols", []),
        mode=GateMode.REQUIRED, verifier=verifier, ledger=ledger,
    )
    assert result.allowed is False
    assert result.status == STATUS_REQUIRED_BLOCKED


def test_required_rejects_expired_verdict():
    signed, fact_packet, candidate, ledger = _build_signed_entry_envelope()
    verifier = FixtureHmacVerifier()
    signed["verdict_expires_at_ist"] = "2000-01-01T00:00:00+05:30"
    result = check_entry_gate(
        signed, fact_packet=fact_packet, candidate=candidate,
        final30_symbols=fact_packet.get("final30_symbols", []),
        mode=GateMode.REQUIRED, verifier=verifier, ledger=ledger,
    )
    assert result.allowed is False
    assert result.status == STATUS_REQUIRED_BLOCKED


def test_required_rejects_fact_hash_mismatch():
    signed, fact_packet, candidate, ledger = _build_signed_entry_envelope()
    verifier = FixtureHmacVerifier()
    other_packet = build_fixture_fact_packet("different-seed")
    result = check_entry_gate(
        signed, fact_packet=other_packet, candidate=candidate,
        final30_symbols=fact_packet.get("final30_symbols", []),
        mode=GateMode.REQUIRED, verifier=verifier, ledger=ledger,
    )
    assert result.allowed is False


def test_required_rejects_candidate_id_mismatch():
    signed, fact_packet, candidate, ledger = _build_signed_entry_envelope()
    verifier = FixtureHmacVerifier()
    wrong_candidate = dict(candidate)
    wrong_candidate["candidate_id"] = "wrong-id"
    result = check_entry_gate(
        signed, fact_packet=fact_packet, candidate=wrong_candidate,
        final30_symbols=fact_packet.get("final30_symbols", []),
        mode=GateMode.REQUIRED, verifier=verifier, ledger=ledger,
    )
    assert result.allowed is False


def test_required_rejects_symbol_mismatch():
    signed, fact_packet, candidate, ledger = _build_signed_entry_envelope()
    verifier = FixtureHmacVerifier()
    wrong_candidate = dict(candidate)
    wrong_candidate["symbol"] = "WRONG"
    result = check_entry_gate(
        signed, fact_packet=fact_packet, candidate=wrong_candidate,
        final30_symbols=fact_packet.get("final30_symbols", []),
        mode=GateMode.REQUIRED, verifier=verifier, ledger=ledger,
    )
    assert result.allowed is False


def test_required_rejects_symbol_not_in_final30():
    signed, fact_packet, candidate, ledger = _build_signed_entry_envelope()
    verifier = FixtureHmacVerifier()
    signed["symbol"] = "UNIVERSE_SYMBOL_100"
    envelope_hash = compute_signing_hash(signed)
    signed["signed_payload_hash"] = envelope_hash
    signed["signature"] = FixtureHmacSigner().sign(signed)
    result = check_entry_gate(
        signed, fact_packet=fact_packet, candidate=candidate,
        final30_symbols=fact_packet.get("final30_symbols", []),
        mode=GateMode.REQUIRED, verifier=verifier, ledger=ledger,
    )
    assert result.allowed is False


def test_required_rejects_tampered_signature():
    signed, fact_packet, candidate, ledger = _build_signed_entry_envelope()
    verifier = FixtureHmacVerifier()
    signed["signature"] = "tampered"
    result = check_entry_gate(
        signed, fact_packet=fact_packet, candidate=candidate,
        final30_symbols=fact_packet.get("final30_symbols", []),
        mode=GateMode.REQUIRED, verifier=verifier, ledger=ledger,
    )
    assert result.allowed is False


def test_required_rejects_legacy_agents_in_votes():
    signed, fact_packet, candidate, ledger = _build_signed_entry_envelope()
    verifier = FixtureHmacVerifier()
    signed["agent_votes"] = [{"agent_id": "legacy_old_ui_agent", "vote": "APPROVE", "confidence": 1.0}]
    result = check_entry_gate(
        signed, fact_packet=fact_packet, candidate=candidate,
        final30_symbols=fact_packet.get("final30_symbols", []),
        mode=GateMode.REQUIRED, verifier=verifier, ledger=ledger,
    )
    assert result.allowed is False


def test_required_rejects_duplicate_agents():
    signed, fact_packet, candidate, ledger = _build_signed_entry_envelope()
    verifier = FixtureHmacVerifier()
    signed["agent_votes"].append(dict(signed["agent_votes"][0]))
    result = check_entry_gate(
        signed, fact_packet=fact_packet, candidate=candidate,
        final30_symbols=fact_packet.get("final30_symbols", []),
        mode=GateMode.REQUIRED, verifier=verifier, ledger=ledger,
    )
    assert result.allowed is False


def test_required_rejects_missing_required_fields():
    signed, fact_packet, candidate, ledger = _build_signed_entry_envelope()
    verifier = FixtureHmacVerifier()
    del signed["verdict_id"]
    result = check_entry_gate(
        signed, fact_packet=fact_packet, candidate=candidate,
        final30_symbols=fact_packet.get("final30_symbols", []),
        mode=GateMode.REQUIRED, verifier=verifier, ledger=ledger,
    )
    assert result.allowed is False


def test_required_rejects_invalid_protocol_version():
    signed, fact_packet, candidate, ledger = _build_signed_entry_envelope()
    verifier = FixtureHmacVerifier()
    signed["protocol_version"] = "cp1-v0"
    result = check_entry_gate(
        signed, fact_packet=fact_packet, candidate=candidate,
        final30_symbols=fact_packet.get("final30_symbols", []),
        mode=GateMode.REQUIRED, verifier=verifier, ledger=ledger,
    )
    assert result.allowed is False


def test_gate_decision_to_dict():
    d = GateDecision()
    d.allowed = True
    d.mode = "DISABLED"
    d.status = "DISABLED_ALLOWED"
    serialized = d.to_dict()
    assert serialized["allowed"] is True
    assert serialized["mode"] == "DISABLED"
    assert serialized["status"] == "DISABLED_ALLOWED"
    assert "reason_codes" in serialized
    assert "blockers" in serialized
    assert "verdict_id" in serialized
    assert "nonce_hash" in serialized
    assert "consumed_nonce" in serialized


def test_gate_decision_defaults():
    d = GateDecision()
    assert d.allowed is False
    assert d.mode == "DISABLED"
    assert d.runtime_authority_enabled is False
    assert d.consumed_nonce is False
    assert d.legacy_agents_seen is False


def test_disabled_allows_malformed_input_without_consuming():
    result = check_entry_gate(None, mode=GateMode.DISABLED)  # type: ignore[arg-type]
    assert result.allowed is True
    assert result.consumed_nonce is False


def test_required_rejects_missing_binding_context_without_crashing():
    signed, _, _, ledger = _build_signed_entry_envelope()
    result = check_entry_gate(signed, mode=GateMode.REQUIRED, ledger=ledger)
    assert result.allowed is False
    assert "missing_gate_context" in result.blockers
    assert ledger.is_consumed(signed["nonce_hash"]) is False


def test_required_rejects_resigned_wrong_lock_protocol_and_action():
    for field, value in (
        ("final30_lock_id", "wrong-lock"),
        ("protocol_version", "cp3-v1"),
        ("action", "EXIT_SHADOW"),
        ("shadow_only", "true"),
    ):
        signed, packet, candidate, ledger = _build_signed_entry_envelope()
        signed[field] = value
        _resign(signed)
        result = check_entry_gate(
            signed, fact_packet=packet, candidate=candidate,
            final30_symbols=packet["final30_symbols"],
            mode=GateMode.REQUIRED, ledger=ledger,
        )
        assert result.allowed is False, field
        assert ledger.is_consumed(signed["nonce_hash"]) is False


def test_required_rejects_unsafe_live_flags():
    for field, value in (
        ("trading_mode", "LIVE"),
        ("LIVE_NOT_ALLOWED", False),
        ("live_order_enabled", True),
        ("allow_live_trading", True),
        ("real_broker_order_path_called", True),
        ("credentials_printed", True),
    ):
        signed, packet, candidate, ledger = _build_signed_entry_envelope()
        candidate[field] = value
        result = check_entry_gate(
            signed, fact_packet=packet, candidate=candidate,
            final30_symbols=packet["final30_symbols"],
            mode=GateMode.REQUIRED, ledger=ledger,
        )
        assert result.allowed is False, field
        assert "unsafe_paper_flags" in result.blockers


def test_required_rejects_quantity_increase_and_stop_widening():
    signed, packet, candidate, ledger = _build_signed_entry_envelope()
    candidate["quantity"] = signed["quantity"] + 1
    result = check_entry_gate(
        signed, fact_packet=packet, candidate=candidate,
        final30_symbols=packet["final30_symbols"], mode=GateMode.REQUIRED, ledger=ledger,
    )
    assert result.allowed is False

    signed, packet, candidate, ledger = _build_signed_entry_envelope()
    candidate["stop_loss"] = signed["stop_loss"] - 1
    result = check_entry_gate(
        signed, fact_packet=packet, candidate=candidate,
        final30_symbols=packet["final30_symbols"], mode=GateMode.REQUIRED, ledger=ledger,
    )
    assert result.allowed is False


def test_required_rejects_resigned_incomplete_council_without_consuming():
    signed, packet, candidate, ledger = _build_signed_entry_envelope()
    signed["agent_votes"].pop()
    signed["agent_vote_hashes"].pop()
    _resign(signed)
    result = check_entry_gate(
        signed, fact_packet=packet, candidate=candidate,
        final30_symbols=packet["final30_symbols"], mode=GateMode.REQUIRED, ledger=ledger,
    )
    assert result.allowed is False
    assert ledger.is_consumed(signed["nonce_hash"]) is False


def test_required_rejects_tampered_fact_packet_and_final30_context():
    signed, packet, candidate, ledger = _build_signed_entry_envelope()
    packet["final30_symbols"] = [candidate["symbol"]]
    result = check_entry_gate(
        signed, fact_packet=packet, candidate=candidate,
        final30_symbols=packet["final30_symbols"], mode=GateMode.REQUIRED, ledger=ledger,
    )
    assert result.allowed is False

    signed, packet, candidate, ledger = _build_signed_entry_envelope()
    result = check_entry_gate(
        signed, fact_packet=packet, candidate=candidate,
        final30_symbols=[candidate["symbol"]], mode=GateMode.REQUIRED, ledger=ledger,
    )
    assert result.allowed is False


def test_required_rejects_stale_candidate_scope_without_consuming():
    for field in ("fact_id", "fact_hash", "run_id", "session_id", "cycle_id", "final30_lock_id"):
        signed, packet, candidate, ledger = _build_signed_entry_envelope()
        candidate[field] = "stale-value"
        result = check_entry_gate(
            signed, fact_packet=packet, candidate=candidate,
            final30_symbols=packet["final30_symbols"], mode=GateMode.REQUIRED, ledger=ledger,
        )
        assert result.allowed is False, field
        assert ledger.is_consumed(signed["nonce_hash"]) is False
