from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.paperclip_entry_verdict import (
    build_fixture_entry_verdict,
    build_fixture_candidate,
    build_entry_verdict_from_shadow,
    ENTRY_ACTION_SCOPE,
    ENTRY_ACTION_EFFECT_ALLOW,
    ENTRY_ACTION_EFFECT_BLOCK,
)
from app.paperclip_entry_gate import (
    GateMode,
    check_entry_gate,
    STATUS_DISABLED_ALLOWED,
    STATUS_SHADOW_WOULD_ALLOW,
    STATUS_SHADOW_WOULD_BLOCK,
    STATUS_REQUIRED_ALLOWED,
    STATUS_REQUIRED_BLOCKED,
)
from app.paperclip_entry_gate_store import (
    write_gate_check,
    write_gate_decision,
    read_latest_gate_check,
    read_latest_gate_decision,
)
from app.paperclip_fact_packet import build_fixture_fact_packet, compute_fact_hash
from app.paperclip_shadow_council import create_shadow_votes
from app.paperclip_shadow_verdict import aggregate_verdict
from app.paperclip_signature import FixtureHmacSigner, FixtureHmacVerifier, compute_signing_hash
from app.paperclip_nonce_ledger import NonceLedger
from app.paperclip_verdict_protocol import build_signed_verdict
from app.paperclip_verdict_validator import (
    validate_signed_verdict,
    validate_entry_gate_verdict,
)


def _build_full_envelope(
    seed: str = "cp4-int-001",
    action_effect: str = "ALLOW_PAPER_ENTRY",
) -> tuple[dict, dict, dict, NonceLedger]:
    fact_packet = build_fixture_fact_packet(seed)
    fact_packet["allowed_action_scope"] = list(ENTRY_ACTION_SCOPE)
    fact_packet["fact_hash"] = compute_fact_hash(fact_packet)
    votes = create_shadow_votes(fact_packet)
    verdict = aggregate_verdict(fact_packet, votes)
    verdict["action"] = "ENTER_SHADOW"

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


# === CP3 backward compat tests ===

def test_cp3_validator_still_rejects_entry_gate_envelope():
    signed, fact_packet, candidate, ledger = _build_full_envelope()
    result = validate_signed_verdict(
        signed, ledger=ledger, expected_fact_packet=fact_packet,
    )
    assert result.valid is False
    assert "action_scope" in " ".join(result.reason_codes).lower() or "action_scope" in str(result.reason_codes)


def test_cp3_validator_still_accepts_cp3_envelope():
    fact_packet = build_fixture_fact_packet()
    votes = create_shadow_votes(fact_packet)
    verdict = aggregate_verdict(fact_packet, votes)
    signed = build_signed_verdict(verdict, fact_packet)
    result = validate_signed_verdict(
        signed, expected_fact_packet=fact_packet,
    )
    assert result.valid is True
    assert result.status == "ACCEPTED_SHADOW"


# === CP4 entry gate validator tests ===

def test_entry_gate_validator_accepts_valid_envelope():
    signed, fact_packet, candidate, ledger = _build_full_envelope()
    result = validate_entry_gate_verdict(
        signed, ledger=ledger, expected_fact_packet=fact_packet,
        expected_candidate=candidate,
        final30_symbols=fact_packet.get("final30_symbols", []),
    )
    assert result.valid is True
    assert result.status == "ACCEPTED_ENTRY_GATE"


def test_entry_gate_validator_rejects_wrong_scope():
    signed, fact_packet, candidate, ledger = _build_full_envelope()
    signed["action_scope"] = ["SHADOW_ONLY"]
    result = validate_entry_gate_verdict(
        signed, ledger=ledger, expected_fact_packet=fact_packet,
        expected_candidate=candidate,
    )
    assert result.valid is False


def test_entry_gate_validator_rejects_fact_hash_mismatch():
    signed, fact_packet, candidate, ledger = _build_full_envelope()
    other_packet = build_fixture_fact_packet("different-seed")
    result = validate_entry_gate_verdict(
        signed, ledger=ledger, expected_fact_packet=other_packet,
        expected_candidate=candidate,
    )
    assert result.valid is False


def test_entry_gate_validator_rejects_candidate_id_mismatch():
    signed, fact_packet, candidate, ledger = _build_full_envelope()
    wrong_candidate = dict(candidate)
    wrong_candidate["candidate_id"] = "wrong-id"
    result = validate_entry_gate_verdict(
        signed, ledger=ledger, expected_fact_packet=fact_packet,
        expected_candidate=wrong_candidate,
    )
    assert result.valid is False


def test_entry_gate_validator_rejects_symbol_not_in_final30():
    signed, fact_packet, candidate, ledger = _build_full_envelope()
    result = validate_entry_gate_verdict(
        signed, ledger=ledger, expected_fact_packet=fact_packet,
        expected_candidate=candidate,
        final30_symbols=["OTHER1", "OTHER2"],
    )
    assert result.valid is False


def test_entry_gate_validator_consumes_nonce_when_requested():
    signed, fact_packet, candidate, ledger = _build_full_envelope()
    result = validate_entry_gate_verdict(
        signed, ledger=ledger, expected_fact_packet=fact_packet,
        expected_candidate=candidate,
        consume=True,
    )
    assert result.valid is True
    assert ledger.is_consumed(signed["nonce_hash"]) is True


def test_entry_gate_validator_does_not_consume_by_default():
    signed, fact_packet, candidate, ledger = _build_full_envelope()
    result = validate_entry_gate_verdict(
        signed, ledger=ledger, expected_fact_packet=fact_packet,
        expected_candidate=candidate,
    )
    assert result.valid is True
    assert ledger.is_consumed(signed["nonce_hash"]) is False


def test_entry_gate_validator_rejects_second_consume():
    signed, fact_packet, candidate, ledger = _build_full_envelope()
    result1 = validate_entry_gate_verdict(
        signed, ledger=ledger, expected_fact_packet=fact_packet,
        expected_candidate=candidate,
        consume=True,
    )
    assert result1.valid is True

    ledger._load()
    result2 = validate_entry_gate_verdict(
        signed, ledger=ledger, expected_fact_packet=fact_packet,
        expected_candidate=candidate,
        consume=True,
    )
    assert result2.valid is False


def test_entry_gate_validator_rejects_legacy_agents():
    signed, fact_packet, candidate, ledger = _build_full_envelope()
    signed["agent_votes"] = [{"agent_id": "legacy_old_agent", "vote": "APPROVE", "confidence": 0.5}]
    result = validate_entry_gate_verdict(
        signed, ledger=ledger, expected_fact_packet=fact_packet,
        expected_candidate=candidate,
    )
    assert result.valid is False


def test_entry_gate_validator_rejects_duplicate_agents():
    signed, fact_packet, candidate, ledger = _build_full_envelope()
    signed["agent_votes"].append(dict(signed["agent_votes"][0]))
    result = validate_entry_gate_verdict(
        signed, ledger=ledger, expected_fact_packet=fact_packet,
        expected_candidate=candidate,
    )
    assert result.valid is False


def test_entry_gate_validator_rejects_expired_verdict():
    signed, fact_packet, candidate, ledger = _build_full_envelope()
    signed["verdict_expires_at_ist"] = "2000-01-01T00:00:00+05:30"
    result = validate_entry_gate_verdict(
        signed, ledger=ledger, expected_fact_packet=fact_packet,
        expected_candidate=candidate,
    )
    assert result.valid is False


# === Dashboard integration ===

def test_dashboard_includes_cp4_section(monkeypatch, tmp_path):
    import app.paperclip_dashboard as dashboard
    monkeypatch.setattr(dashboard, "DATA_DIR", tmp_path)
    status = dashboard.build_dashboard_status()
    assert "paperclip_entry_gate_cp4" in status
    cp4 = status["paperclip_entry_gate_cp4"]
    assert cp4["cp4_status"] == "FOUNDATION_ONLY"
    assert cp4["runtime_authority"] == "DISABLED_BY_DEFAULT"


def test_dashboard_cp4_legacy_section_is_ignored(monkeypatch, tmp_path):
    import app.paperclip_dashboard as dashboard
    monkeypatch.setattr(dashboard, "DATA_DIR", tmp_path)
    status = dashboard.build_dashboard_status()
    cp4 = status["paperclip_entry_gate_cp4"]
    legacy = cp4["legacy_41"]
    assert legacy["status"] == "IGNORED_FOR_RUNTIME_AUTHORITY"


def test_dashboard_cp4_reads_gate_artifacts(monkeypatch, tmp_path):
    import app.paperclip_dashboard as dashboard
    import app.paperclip_entry_gate_store as store
    monkeypatch.setattr(dashboard, "DATA_DIR", tmp_path)
    monkeypatch.setattr(store, "_gate_dir", lambda *a, **kw: tmp_path / "data" / "paperclip_entry_gate", raising=False)
    write_gate_check({"fact_id": "f1", "fact_hash": "fh1"}, project_root=tmp_path)
    write_gate_decision({"allowed": True, "mode": "REQUIRED", "status": "REQUIRED_ALLOWED"}, project_root=tmp_path)

    status = dashboard.build_dashboard_status()
    cp4 = status["paperclip_entry_gate_cp4"]
    assert cp4["gate_check_available"] is True
    assert cp4["gate_decision_available"] is True
    assert cp4["decision_allowed"] is True
    assert cp4["decision_mode"] == "REQUIRED"


def test_dashboard_cp4_does_not_mutate_runtime(monkeypatch, tmp_path):
    import app.paperclip_dashboard as dashboard
    monkeypatch.setattr(dashboard, "DATA_DIR", tmp_path)
    before = {path.name: path.read_bytes() for path in tmp_path.iterdir() if path.is_file()}
    status = dashboard.build_dashboard_status()
    after = {path.name: path.read_bytes() for path in tmp_path.iterdir() if path.is_file()}
    assert before == after


# === Gate store + gate integration ===

def test_gate_check_written_by_cli_matches_decision(tmp_path):
    signed, fact_packet, candidate, ledger = _build_full_envelope()
    verifier = FixtureHmacVerifier()
    decision = check_entry_gate(
        signed, fact_packet=fact_packet, candidate=candidate,
        final30_symbols=fact_packet.get("final30_symbols", []),
        mode=GateMode.REQUIRED, verifier=verifier, ledger=ledger,
    )
    write_gate_check({
        "fact_id": fact_packet["fact_id"],
        "fact_hash": fact_packet["fact_hash"],
    }, project_root=tmp_path)
    write_gate_decision(decision.to_dict(), project_root=tmp_path)

    check = read_latest_gate_check(project_root=tmp_path)
    assert check["fact_id"] == fact_packet["fact_id"]
    assert check["fact_hash"] == fact_packet["fact_hash"]

    stored = read_latest_gate_decision(project_root=tmp_path)
    assert stored["allowed"] == decision.allowed
    assert stored["status"] == decision.status
    assert stored["mode"] == decision.mode


# === Safety: no agent_bridge, no runtime, no order ===

def test_no_forbidden_imports():
    import app.paperclip_entry_gate as gate
    import app.paperclip_entry_verdict as ev
    import app.paperclip_entry_gate_store as store
    assert not hasattr(gate, "paper_broker")
    assert not hasattr(ev, "paper_broker")
    assert not hasattr(store, "paper_broker")
    assert not hasattr(gate, "risk_engine")
    assert not hasattr(ev, "risk_engine")
    assert not hasattr(store, "risk_engine")
