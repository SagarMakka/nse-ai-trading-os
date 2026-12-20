from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import storage
from app.agent_bridge import create_candidate, approve_candidate_and_execute
from app.paperclip_agent_bridge_gate import PaperclipBridgeGateConfig
from app.paperclip_entry_gate import GateMode
from app.paperclip_fact_packet import build_fixture_fact_packet, compute_fact_hash
from app.paperclip_shadow_council import create_shadow_votes
from app.paperclip_shadow_verdict import aggregate_verdict
from app.paperclip_signature import FixtureHmacSigner
from app.paperclip_nonce_ledger import NonceLedger
from app.paperclip_verdict_protocol import build_signed_verdict
from app.paperclip_entry_verdict import build_entry_verdict_from_shadow, build_fixture_candidate, ENTRY_ACTION_SCOPE
from app.paperclip_dashboard import build_dashboard_status


def _cfg(**overrides):
    base = dict(
        trading_mode="PAPER",
        allow_live_trading=False,
        dhan_live_order_enabled=False,
        dhan_exchange_segment="NSE_EQ",
        dhan_product_type="INTRADAY",
        max_trades_per_day=5,
        max_open_positions=5,
        max_risk_per_trade=500.0,
        max_daily_loss=1500.0,
        min_confidence=60,
        min_rr=1.0,
        agent_bridge_pending_expiry_seconds=60,
        symbols=["RELIANCE", "INFY"],
        data_provider="DEMO",
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _candidate(symbol="RELIANCE"):
    return {
        "symbol": symbol,
        "direction": "BUY",
        "strategy": "DEMO_MOMENTUM",
        "entry_price": 100.0,
        "stop_loss": 99.0,
        "target": 102.0,
        "confidence": 80,
        "rr": 2.0,
        "change_pct": 0.5,
    }


def _risk(qty=10):
    return {"approved": True, "reason": "Risk approved", "quantity": qty, "risk_per_share": 1.0}


def _approve_risk(candidate, market, cfg):
    return {"approved": True, "reason": "Risk approved", "quantity": 10, "risk_per_share": 1.0}


def _tmp_data(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()


def _build_signed_entry_envelope(
    seed: str = "cp5-int-test",
    override_candidate_id: str | None = None,
    bridge_record: dict | None = None,
) -> tuple[dict, dict, dict]:
    fact_packet = build_fixture_fact_packet(seed)
    if bridge_record is not None:
        fact_packet["final30_symbols"] = [bridge_record["symbol"]]
    fact_packet["allowed_action_scope"] = list(ENTRY_ACTION_SCOPE)
    fact_packet["fact_hash"] = compute_fact_hash(fact_packet)
    votes = create_shadow_votes(fact_packet)
    verdict = aggregate_verdict(fact_packet, votes)
    verdict["action"] = "ENTER_SHADOW"
    verdict["action_effect"] = "NONE"
    candidate = build_fixture_candidate()
    if bridge_record is not None:
        candidate.update({
            "symbol": bridge_record["symbol"],
            "strategy_id": bridge_record["strategy"],
            "direction": bridge_record["direction"],
            "entry_price_reference": bridge_record["entry_price"],
            "quantity": bridge_record["quantity"],
            "stop_loss": bridge_record["stop_loss"],
            "target": bridge_record["target"],
        })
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


def test_full_flow_required_with_valid_verdict(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.agent_bridge as bridge
    monkeypatch.setattr(bridge, "paper_order", lambda candidate, risk: {"order_id": "PAPER-OK"})
    rec = create_candidate(_candidate(), _risk(), _cfg())
    envelope, fact_packet, _ = _build_signed_entry_envelope("cp5-int-valid", override_candidate_id=rec["candidate_id"], bridge_record=rec)
    gate_cfg = PaperclipBridgeGateConfig(
        mode=GateMode.REQUIRED,
        verdict_envelope=envelope,
        fact_packet=fact_packet,
        final30_symbols=fact_packet.get("final30_symbols", []),
        ledger_path=tmp_path / "nonce-ledger.json",
    )
    result = approve_candidate_and_execute(
        rec["candidate_id"], "CTO", "go", _cfg(), {"market_open": True}, _approve_risk,
        gate_config=gate_cfg,
    )
    assert result["ok"] is True
    assert result["candidate"]["status"] == "EXECUTED"


def test_full_flow_required_blocks_with_tampered_verdict(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.agent_bridge as bridge
    monkeypatch.setattr(bridge, "paper_order", lambda *args: (_ for _ in ()).throw(AssertionError("broker called")))
    rec = create_candidate(_candidate(), _risk(), _cfg())
    envelope, fact_packet, _ = _build_signed_entry_envelope("cp5-int-tampered", override_candidate_id=rec["candidate_id"], bridge_record=rec)
    envelope["signature"] = "tampered"
    gate_cfg = PaperclipBridgeGateConfig(
        mode=GateMode.REQUIRED,
        verdict_envelope=envelope,
        fact_packet=fact_packet,
        final30_symbols=fact_packet.get("final30_symbols", []),
        ledger_path=tmp_path / "nonce-ledger.json",
    )
    result = approve_candidate_and_execute(
        rec["candidate_id"], "CTO", "go", _cfg(), {"market_open": True}, _approve_risk,
        gate_config=gate_cfg,
    )
    assert result["ok"] is False
    assert result["blocked"] is True
    gate = result.get("paperclip_gate_result", {})
    blockers = gate.get("blockers", [])
    assert any("signature" in b.lower() for b in blockers)


def test_required_verdict_for_different_candidate_never_calls_broker(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.agent_bridge as bridge
    calls = []
    monkeypatch.setattr(bridge, "paper_order", lambda *args: calls.append(args) or {"order_id": "UNEXPECTED"})
    rec = create_candidate(_candidate(), _risk(), _cfg())
    envelope, fact_packet, _ = _build_signed_entry_envelope("cp5-wrong-candidate")
    gate_cfg = PaperclipBridgeGateConfig(
        mode=GateMode.REQUIRED,
        verdict_envelope=envelope,
        fact_packet=fact_packet,
        final30_symbols=fact_packet["final30_symbols"],
        ledger_path=tmp_path / "nonce-ledger.json",
    )
    result = approve_candidate_and_execute(
        rec["candidate_id"], "CTO", "go", _cfg(), {"market_open": True}, _approve_risk,
        gate_config=gate_cfg,
    )
    assert result["blocked"] is True
    assert calls == []


def test_required_unsafe_bridge_flags_never_call_broker(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.agent_bridge as bridge
    calls = []
    monkeypatch.setattr(bridge, "paper_order", lambda *args: calls.append(args) or {"order_id": "UNEXPECTED"})
    cfg = _cfg(live_order_enabled=True)
    rec = create_candidate(_candidate(), _risk(), cfg)
    envelope, fact_packet, _ = _build_signed_entry_envelope(
        "cp5-unsafe-flags", override_candidate_id=rec["candidate_id"], bridge_record=rec,
    )
    gate_cfg = PaperclipBridgeGateConfig(
        mode=GateMode.REQUIRED,
        verdict_envelope=envelope,
        fact_packet=fact_packet,
        final30_symbols=fact_packet["final30_symbols"],
        ledger_path=tmp_path / "nonce-ledger.json",
    )
    result = approve_candidate_and_execute(
        rec["candidate_id"], "CTO", "go", cfg, {"market_open": True}, _approve_risk,
        gate_config=gate_cfg,
    )
    assert result["blocked"] is True
    assert calls == []
    assert "unsafe_paper_flags" in result["paperclip_gate_result"]["blockers"]


def test_disabled_mode_with_valid_verdict_still_passes(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.agent_bridge as bridge
    monkeypatch.setattr(bridge, "paper_order", lambda candidate, risk: {"order_id": "PAPER-OK"})
    rec = create_candidate(_candidate(), _risk(), _cfg())
    envelope, fact_packet, _ = _build_signed_entry_envelope("cp5-int-disabled", override_candidate_id=rec["candidate_id"], bridge_record=rec)
    gate_cfg = PaperclipBridgeGateConfig(
        mode=GateMode.DISABLED,
        verdict_envelope=envelope,
        fact_packet=fact_packet,
    )
    result = approve_candidate_and_execute(
        rec["candidate_id"], "CTO", "go", _cfg(), {"market_open": True}, _approve_risk,
        gate_config=gate_cfg,
    )
    assert result["ok"] is True


def test_shadow_validate_with_tampered_verdict_allows(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.agent_bridge as bridge
    monkeypatch.setattr(bridge, "paper_order", lambda candidate, risk: {"order_id": "PAPER-OK"})
    rec = create_candidate(_candidate(), _risk(), _cfg())
    envelope, fact_packet, _ = _build_signed_entry_envelope("cp5-int-shadow-tampered", override_candidate_id=rec["candidate_id"], bridge_record=rec)
    envelope["signature"] = "bad-sig"
    gate_cfg = PaperclipBridgeGateConfig(
        mode=GateMode.SHADOW_VALIDATE,
        verdict_envelope=envelope,
        fact_packet=fact_packet,
    )
    result = approve_candidate_and_execute(
        rec["candidate_id"], "CTO", "go", _cfg(), {"market_open": True}, _approve_risk,
        gate_config=gate_cfg,
    )
    assert result["ok"] is True


def test_no_gate_config_behaves_identically_to_before(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.agent_bridge as bridge
    monkeypatch.setattr(bridge, "paper_order", lambda candidate, risk: {"order_id": "PAPER-OK"})
    rec = create_candidate(_candidate(), _risk(), _cfg())
    result = approve_candidate_and_execute(
        rec["candidate_id"], "CTO", "go", _cfg(), {"market_open": True}, _approve_risk,
    )
    assert result["ok"] is True
    assert "paperclip_gate_result" not in result


def test_gate_decision_returned_in_hook_result(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.agent_bridge as bridge
    monkeypatch.setattr(bridge, "paper_order", lambda candidate, risk: {"order_id": "PAPER-OK"})
    rec = create_candidate(_candidate(), _risk(), _cfg())
    envelope, fact_packet, _ = _build_signed_entry_envelope("cp5-int-store", override_candidate_id=rec["candidate_id"], bridge_record=rec)
    gate_cfg = PaperclipBridgeGateConfig(
        mode=GateMode.REQUIRED,
        verdict_envelope=envelope,
        fact_packet=fact_packet,
        final30_symbols=fact_packet.get("final30_symbols", []),
        ledger_path=tmp_path / "nonce-ledger.json",
    )
    result = approve_candidate_and_execute(
        rec["candidate_id"], "CTO", "go", _cfg(), {"market_open": True}, _approve_risk,
        gate_config=gate_cfg,
    )
    assert result["ok"] is True
    assert result["candidate"]["status"] == "EXECUTED"
    assert result["paperclip_gate_result"]["gate_status"] == "REQUIRED_ALLOWED"
    assert result["paperclip_gate_result"]["nonce_consumed"] is True


def test_dashboard_includes_cp5_section(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    status = build_dashboard_status()
    assert "paperclip_agent_bridge_gate_cp5" in status
    cp5 = status["paperclip_agent_bridge_gate_cp5"]
    assert cp5["cp5_status"] == "DEFAULT_DISABLED_HOOK"
    assert cp5["default_mode"] == "DISABLED"
    assert cp5["hook_location"] == "app.agent_bridge.approve_candidate_and_execute"
