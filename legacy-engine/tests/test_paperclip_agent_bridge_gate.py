from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.paperclip_entry_gate import GateMode
from app.paperclip_agent_bridge_gate import (
    PaperclipBridgeGateConfig,
    PaperclipBridgeGateResult,
    check_bridge_gate,
)
from app.paperclip_fact_packet import build_fixture_fact_packet, compute_fact_hash
from app.paperclip_shadow_council import create_shadow_votes
from app.paperclip_shadow_verdict import aggregate_verdict
from app.paperclip_signature import FixtureHmacSigner
from app.paperclip_nonce_ledger import NonceLedger
from app.paperclip_verdict_protocol import build_signed_verdict
from app.paperclip_entry_verdict import build_entry_verdict_from_shadow, build_fixture_candidate, ENTRY_ACTION_SCOPE

SAFE_RUNTIME = {
    "trading_mode": "PAPER",
    "LIVE_NOT_ALLOWED": True,
    "live_order_enabled": False,
    "allow_live_trading": False,
    "real_broker_order_path_called": False,
    "credentials_printed": False,
}


def _bridge_item(candidate: dict) -> dict:
    return {
        "candidate_id": candidate["candidate_id"],
        "symbol": candidate["symbol"],
        "strategy": candidate["strategy_id"],
        "direction": candidate["direction"],
        "entry_price": candidate["entry_price_reference"],
        "quantity": candidate["quantity"],
        "stop_loss": candidate["stop_loss"],
        "target": candidate["target"],
    }


def _build_signed_entry_envelope(
    seed: str = "cp5-bridge-test",
    override_candidate_id: str | None = None,
) -> tuple[dict, dict, dict]:
    fact_packet = build_fixture_fact_packet(seed)
    fact_packet["allowed_action_scope"] = list(ENTRY_ACTION_SCOPE)
    fact_packet["fact_hash"] = compute_fact_hash(fact_packet)
    votes = create_shadow_votes(fact_packet)
    verdict = aggregate_verdict(fact_packet, votes)
    verdict["action"] = "ENTER_SHADOW"
    verdict["action_effect"] = "NONE"
    candidate = build_fixture_candidate()
    if override_candidate_id is not None:
        candidate["candidate_id"] = override_candidate_id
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
    verdict["action_effect"] = "ALLOW_PAPER_ENTRY"
    verdict["action_scope"] = list(ENTRY_ACTION_SCOPE)
    signer = FixtureHmacSigner()
    ledger = NonceLedger()
    signed = build_signed_verdict(verdict, fact_packet, signer=signer, ledger=ledger)
    return signed, fact_packet, candidate


def test_disabled_mode_returns_immediately():
    config = PaperclipBridgeGateConfig(mode=GateMode.DISABLED)
    result = check_bridge_gate({"symbol": "RELIANCE"}, config)
    assert result.should_continue is True
    assert result.allowed is True
    assert result.gate_mode == "DISABLED"
    assert result.gate_status == "DISABLED_ALLOWED"


def test_disabled_default_config():
    config = PaperclipBridgeGateConfig()
    result = check_bridge_gate({}, config)
    assert result.should_continue is True
    assert result.gate_mode == "DISABLED"


def test_config_is_active():
    disabled = PaperclipBridgeGateConfig(mode=GateMode.DISABLED)
    shadow = PaperclipBridgeGateConfig(mode=GateMode.SHADOW_VALIDATE)
    required = PaperclipBridgeGateConfig(mode=GateMode.REQUIRED)
    assert not disabled.is_active()
    assert shadow.is_active()
    assert required.is_active()


def test_config_has_verdict():
    no_verdict = PaperclipBridgeGateConfig(mode=GateMode.REQUIRED)
    with_verdict = PaperclipBridgeGateConfig(mode=GateMode.REQUIRED, verdict_envelope={"key": "val"})
    assert not no_verdict.has_verdict()
    assert with_verdict.has_verdict()


def test_disabled_result_factory():
    result = PaperclipBridgeGateResult.disabled_result()
    assert result.should_continue is True
    assert result.gate_mode == "DISABLED"
    assert result.allowed is True
    assert result.blockers == []


def test_shadow_validate_without_verdict_allows():
    config = PaperclipBridgeGateConfig(
        mode=GateMode.SHADOW_VALIDATE,
        fact_packet={"fact_id": "f1"},
    )
    result = check_bridge_gate({"symbol": "RELIANCE"}, config)
    assert result.should_continue is True
    assert result.allowed is False
    assert result.gate_status == "SHADOW_WOULD_BLOCK"


def test_required_without_verdict_blocks():
    config = PaperclipBridgeGateConfig(
        mode=GateMode.REQUIRED,
        fact_packet={"fact_id": "f1"},
    )
    result = check_bridge_gate({"symbol": "RELIANCE"}, config)
    assert result.should_continue is False
    assert result.allowed is False
    assert "missing_verdict_envelope" in result.blockers


def test_required_without_fact_packet_blocks():
    config = PaperclipBridgeGateConfig(
        mode=GateMode.REQUIRED,
        verdict_envelope={"key": "val"},
    )
    result = check_bridge_gate({"symbol": "RELIANCE"}, config)
    assert result.should_continue is False
    assert "missing_fact_packet" in result.blockers


def test_shadow_validate_without_fact_packet_allows():
    config = PaperclipBridgeGateConfig(
        mode=GateMode.SHADOW_VALIDATE,
        verdict_envelope={"key": "val"},
    )
    result = check_bridge_gate({"symbol": "RELIANCE"}, config)
    assert result.should_continue is True
    assert result.allowed is False
    assert result.gate_status == "SHADOW_WOULD_BLOCK"


def test_required_with_valid_verdict_passes(tmp_path):
    envelope, fact_packet, candidate = _build_signed_entry_envelope("cp5-bridge-valid")
    config = PaperclipBridgeGateConfig(
        mode=GateMode.REQUIRED,
        verdict_envelope=envelope,
        fact_packet=fact_packet,
        final30_symbols=fact_packet.get("final30_symbols", []),
        ledger_path=tmp_path / "nonce_ledger.json",
    )
    result = check_bridge_gate(_bridge_item(candidate), config, runtime_safety=SAFE_RUNTIME)
    assert result.should_continue is True
    assert result.allowed is True
    assert result.gate_mode == "REQUIRED"
    assert result.gate_status in ("REQUIRED_ALLOWED",)


def test_shadow_validate_with_valid_verdict_passes():
    envelope, fact_packet, candidate = _build_signed_entry_envelope("cp5-bridge-shadow")
    config = PaperclipBridgeGateConfig(
        mode=GateMode.SHADOW_VALIDATE,
        verdict_envelope=envelope,
        fact_packet=fact_packet,
        final30_symbols=fact_packet.get("final30_symbols", []),
    )
    result = check_bridge_gate(_bridge_item(candidate), config, runtime_safety=SAFE_RUNTIME)
    assert result.should_continue is True
    assert result.allowed is True


def test_candidate_field_mapping():
    bridge_item = {
        "symbol": "TCS",
        "direction": "BUY",
        "strategy": "MOMENTUM",
        "entry_price": 150.0,
        "quantity": 10,
        "stop_loss": 149.0,
        "target": 153.0,
        "candidate_id": "CAND-CP5-001",
    }
    config = PaperclipBridgeGateConfig(mode=GateMode.DISABLED)
    result = check_bridge_gate(bridge_item, config)
    assert result.should_continue is True


def test_result_from_disabled_config():
    config = PaperclipBridgeGateConfig(mode=GateMode.DISABLED)
    result = check_bridge_gate({"symbol": "HDFC"}, config)
    assert isinstance(result, PaperclipBridgeGateResult)
    assert result.gate_mode == "DISABLED"


def test_required_with_replayed_nonce_blocks(tmp_path):
    envelope, fact_packet, candidate = _build_signed_entry_envelope("cp5-bridge-replay")
    ledger = NonceLedger(ledger_path=tmp_path / "nonce_ledger.json")
    config = PaperclipBridgeGateConfig(
        mode=GateMode.REQUIRED,
        verdict_envelope=envelope,
        fact_packet=fact_packet,
        ledger_path=ledger._ledger_path,
        final30_symbols=fact_packet.get("final30_symbols", []),
    )
    bridge_candidate = _bridge_item(candidate)
    result = check_bridge_gate(bridge_candidate, config, runtime_safety=SAFE_RUNTIME)
    assert result.should_continue is True, f"First check failed: {result.blockers}"
    result2 = check_bridge_gate(bridge_candidate, config, runtime_safety=SAFE_RUNTIME)
    assert result2.should_continue is False, f"Second check unexpectedly passed: {result2.blockers}"
    assert any("nonce" in b.lower() for b in result2.blockers), f"Expected nonce-related blocker, got: {result2.blockers}"


def test_disabled_mode_does_not_consume_nonce(tmp_path):
    envelope, fact_packet, candidate = _build_signed_entry_envelope("cp5-bridge-nonce-safe")
    ledger = NonceLedger(ledger_path=tmp_path / "nonce_ledger.json")
    initial_consumed = len(ledger._consumed)
    config = PaperclipBridgeGateConfig(
        mode=GateMode.DISABLED,
        verdict_envelope=envelope,
        fact_packet=fact_packet,
        ledger_path=ledger._ledger_path,
    )
    check_bridge_gate({"symbol": "RELIANCE"}, config)
    after_consumed = len(ledger._consumed)
    assert after_consumed == initial_consumed


def test_required_rejects_envelope_for_different_bridge_candidate(tmp_path):
    envelope, fact_packet, candidate = _build_signed_entry_envelope("cp5-different-candidate")
    item = _bridge_item(candidate)
    item["candidate_id"] = "ACTUAL-BRIDGE-CANDIDATE"
    config = PaperclipBridgeGateConfig(
        mode=GateMode.REQUIRED,
        verdict_envelope=envelope,
        fact_packet=fact_packet,
        final30_symbols=fact_packet["final30_symbols"],
        ledger_path=tmp_path / "ledger.json",
    )
    result = check_bridge_gate(item, config, runtime_safety=SAFE_RUNTIME)
    assert result.should_continue is False
    assert any("candidate_id" in reason for reason in result.reason_codes)


def test_required_rejects_missing_runtime_safety_and_disabled_consumption(tmp_path):
    envelope, fact_packet, candidate = _build_signed_entry_envelope("cp5-runtime-safety")
    config = PaperclipBridgeGateConfig(
        mode=GateMode.REQUIRED,
        verdict_envelope=envelope,
        fact_packet=fact_packet,
        final30_symbols=fact_packet["final30_symbols"],
        ledger_path=tmp_path / "ledger.json",
    )
    result = check_bridge_gate(_bridge_item(candidate), config)
    assert result.should_continue is False
    assert any("safety flag" in reason for reason in result.reason_codes)

    config.consume_required_nonce = False
    result = check_bridge_gate(_bridge_item(candidate), config, runtime_safety=SAFE_RUNTIME)
    assert result.should_continue is False
    assert "required_nonce_consumption_disabled" in result.blockers
