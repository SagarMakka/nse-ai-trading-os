from __future__ import annotations

import importlib
import sys
from types import ModuleType, SimpleNamespace


def _fresh_reporting_module():
    sys.modules.pop("app.reporting", None)
    sys.modules.pop("app.dhan_broker", None)
    return importlib.import_module("app.reporting")


def _cfg():
    return SimpleNamespace(
        trading_mode="PAPER",
        data_provider="DEMO",
        symbols=["INFY"],
        allow_live_trading=False,
        dhan_live_order_enabled=False,
        dhan_client_id="",
        dhan_access_token="",
        live_approval_code="",
        paper_max_open_positions=10,
        paper_max_trades_per_day=10,
        max_open_positions=1,
        max_trades_per_day=3,
        max_daily_loss=1500.0,
        max_risk_per_trade=100.0,
        min_confidence=70,
        min_rr=1.2,
    )


def test_importing_reporting_does_not_import_dhan_broker():
    mod = _fresh_reporting_module()

    assert mod is not None
    assert "app.dhan_broker" not in sys.modules


def test_war_room_status_lazily_imports_dhan_health(monkeypatch):
    mod = _fresh_reporting_module()
    calls = []
    fake_broker = ModuleType("app.dhan_broker")
    fake_broker.health = lambda cfg: calls.append(cfg) or {"status": "MOCKED"}
    monkeypatch.setitem(sys.modules, "app.dhan_broker", fake_broker)
    monkeypatch.setattr(mod, "load_config", _cfg)
    monkeypatch.setattr(mod, "read_json", lambda name, default: default)
    monkeypatch.setattr(mod, "kill_status", lambda: {"halted": False, "reason": ""})
    monkeypatch.setattr(mod, "paper_trades_today", lambda daily_state: 0)
    monkeypatch.setattr(mod, "find_security_ids", lambda symbols: {"mapping": {}, "missing": []})

    result = mod.war_room_status()

    assert result["broker_health"] == {"status": "MOCKED"}
    assert calls and calls[0].trading_mode == "PAPER"


def test_operator_daily_summary_phase4_payload_passthrough_without_data_reads(monkeypatch):
    mod = _fresh_reporting_module()

    def forbidden_read(*args, **kwargs):
        raise AssertionError("operator_daily_summary must not read data when inputs are injected")

    monkeypatch.setattr("app.storage.read_json", forbidden_read)
    from app.phase5.phase4_payload_validator import build_phase4_advisory_payload

    payload = build_phase4_advisory_payload(
        [
            {
                "section_name": "OPERATOR_INTELLIGENCE",
                "advisory_only": True,
                "execution_action": "NONE",
                "status": "OK",
                "summary": "Market conditions normal",
            }
        ]
    )

    result = mod.operator_daily_summary(
        positions=[],
        daily_state={
            "gross_realized_pnl": 100.0,
            "net_realized_pnl": 90.0,
            "paper_charges": 10.0,
            "trading_mode": "PAPER",
        },
        market_context={},
        trade_decision={},
        safety_data={},
        warnings=[],
        phase4_advisory_payload=payload,
    )

    assert result["phase4_advisory_payload"]["valid"] is True
    assert result["phase4_advisory_payload"]["section_count"] == 1
    assert "app.dhan_broker" not in sys.modules
