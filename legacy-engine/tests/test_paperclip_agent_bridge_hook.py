from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import storage
from app.agent_bridge import (
    create_candidate,
    approve_candidate_and_execute,
)
from app.paperclip_agent_bridge_gate import PaperclipBridgeGateConfig
from app.paperclip_entry_gate import GateMode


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


def _candidate(symbol="RELIANCE", strategy="DEMO_MOMENTUM"):
    return {
        "symbol": symbol,
        "direction": "BUY",
        "strategy": strategy,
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


def test_default_gate_config_is_none_by_default():
    config = PaperclipBridgeGateConfig()
    assert config.mode == GateMode.DISABLED
    assert config.is_active() is False


def test_no_gate_config_passes_through(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.agent_bridge as bridge
    monkeypatch.setattr(bridge, "paper_order", lambda candidate, risk: {"order_id": "PAPER-MOCK"})
    rec = create_candidate(_candidate(), _risk(), _cfg())
    result = approve_candidate_and_execute(
        rec["candidate_id"], "CTO", "go", _cfg(), {"market_open": True}, _approve_risk,
        gate_config=None,
    )
    assert result["ok"] is True
    assert result.get("paperclip_gate_result") is None


def test_gate_config_disabled_passes_through(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.agent_bridge as bridge
    monkeypatch.setattr(bridge, "paper_order", lambda candidate, risk: {"order_id": "PAPER-MOCK"})
    rec = create_candidate(_candidate(), _risk(), _cfg())
    gate_cfg = PaperclipBridgeGateConfig(mode=GateMode.DISABLED)
    result = approve_candidate_and_execute(
        rec["candidate_id"], "CTO", "go", _cfg(), {"market_open": True}, _approve_risk,
        gate_config=gate_cfg,
    )
    assert result["ok"] is True


def test_gate_config_shadow_validate_allows_without_verdict(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.agent_bridge as bridge
    monkeypatch.setattr(bridge, "paper_order", lambda candidate, risk: {"order_id": "PAPER-MOCK"})
    rec = create_candidate(_candidate(), _risk(), _cfg())
    gate_cfg = PaperclipBridgeGateConfig(
        mode=GateMode.SHADOW_VALIDATE,
        verdict_envelope=None,
        fact_packet=None,
    )
    result = approve_candidate_and_execute(
        rec["candidate_id"], "CTO", "go", _cfg(), {"market_open": True}, _approve_risk,
        gate_config=gate_cfg,
    )
    assert result["ok"] is True


def test_gate_config_required_blocks_without_verdict(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.agent_bridge as bridge
    monkeypatch.setattr(bridge, "paper_order", lambda *args: (_ for _ in ()).throw(AssertionError("broker called")))
    rec = create_candidate(_candidate(), _risk(), _cfg())
    gate_cfg = PaperclipBridgeGateConfig(
        mode=GateMode.REQUIRED,
        verdict_envelope=None,
        fact_packet=None,
    )
    result = approve_candidate_and_execute(
        rec["candidate_id"], "CTO", "go", _cfg(), {"market_open": True}, _approve_risk,
        gate_config=gate_cfg,
    )
    assert result["ok"] is False
    assert result["blocked"] is True
    assert "paperclip_gate_result" in result
    gate = result["paperclip_gate_result"]
    assert gate["gate_mode"] == "REQUIRED"
    assert "missing_verdict_envelope" in gate.get("blockers", [])


def test_gate_config_shadow_validate_does_not_block_without_fact(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.agent_bridge as bridge
    monkeypatch.setattr(bridge, "paper_order", lambda candidate, risk: {"order_id": "PAPER-MOCK"})
    rec = create_candidate(_candidate(), _risk(), _cfg())
    gate_cfg = PaperclipBridgeGateConfig(
        mode=GateMode.SHADOW_VALIDATE,
        verdict_envelope={"k": "v"},
        fact_packet=None,
    )
    result = approve_candidate_and_execute(
        rec["candidate_id"], "CTO", "go", _cfg(), {"market_open": True}, _approve_risk,
        gate_config=gate_cfg,
    )
    assert result["ok"] is True


def test_gate_config_required_blocks_without_fact(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.agent_bridge as bridge
    monkeypatch.setattr(bridge, "paper_order", lambda *args: (_ for _ in ()).throw(AssertionError("broker called")))
    rec = create_candidate(_candidate(), _risk(), _cfg())
    gate_cfg = PaperclipBridgeGateConfig(
        mode=GateMode.REQUIRED,
        verdict_envelope={"k": "v"},
        fact_packet=None,
    )
    result = approve_candidate_and_execute(
        rec["candidate_id"], "CTO", "go", _cfg(), {"market_open": True}, _approve_risk,
        gate_config=gate_cfg,
    )
    assert result["ok"] is False
    assert result["blocked"] is True
    assert "paperclip_gate_result" in result
