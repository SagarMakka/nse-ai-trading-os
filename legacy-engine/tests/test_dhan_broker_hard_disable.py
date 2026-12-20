from __future__ import annotations

import ast
from itertools import product
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests

from app import storage


ROOT = Path(__file__).resolve().parents[1]
EXPECTED_STATUS = "LIVE_ORDER_EXECUTION_HARD_DISABLED"
EXPECTED_REASON = "REAL_DHAN_ORDER_EXECUTION_DISABLED_IN_PAPER_ONLY_REPOSITORY"


def _cfg(**overrides):
    values = {
        "trading_mode": "PAPER",
        "allow_live_trading": False,
        "dhan_live_order_enabled": False,
        "dhan_client_id": "",
        "dhan_access_token": "",
        "live_approval_code": "",
        "data_provider": "DHAN",
        "dhan_exchange_segment": "NSE_EQ",
        "dhan_product_type": "INTRADAY",
        "max_trades_per_day": 5,
        "paper_max_trades_per_day": 5,
        "max_open_positions": 5,
        "paper_max_open_positions": 5,
        "max_risk_per_trade": 500.0,
        "max_daily_loss": 1500.0,
        "min_confidence": 60,
        "min_rr": 1.0,
        "agent_bridge_pending_expiry_seconds": 60,
        "symbols": ["RELIANCE", "INFY"],
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _candidate():
    return {
        "symbol": "RELIANCE",
        "direction": "BUY",
        "strategy": "HARD_DISABLE_TEST",
        "entry_price": 100.0,
        "stop_loss": 99.0,
        "target": 102.0,
        "confidence": 80,
        "rr": 2.0,
        "change_pct": 0.5,
    }


def _risk():
    return {
        "approved": True,
        "reason": "test-only approved risk",
        "quantity": 1,
        "risk_per_share": 1.0,
    }


def _install_transport_bombs(monkeypatch):
    calls = []

    def fail_transport(*args, **kwargs):
        calls.append((args, kwargs))
        raise AssertionError("real HTTP transport must never be called")

    monkeypatch.setattr(requests, "post", fail_transport)
    monkeypatch.setattr(requests.sessions.Session, "request", fail_transport)
    return calls


def _static_string(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = _static_string(node.left)
        right = _static_string(node.right)
        if left is not None and right is not None:
            return left + right
    return None


@pytest.mark.parametrize(
    (
        "mode",
        "allow_live",
        "live_enabled",
        "client_present",
        "token_present",
        "approval_present",
    ),
    list(
        product(
            ("PAPER", "LIVE"),
            (False, True),
            (False, True),
            (False, True),
            (False, True),
            (False, True),
        )
    ),
)
def test_low_level_dhan_order_is_blocked_for_every_flag_combination(
    monkeypatch,
    mode,
    allow_live,
    live_enabled,
    client_present,
    token_present,
    approval_present,
):
    import app.dhan_broker as broker

    transport_calls = _install_transport_bombs(monkeypatch)
    monkeypatch.setattr(broker, "audit", lambda *_args, **_kwargs: None)
    cfg = _cfg(
        trading_mode=mode,
        allow_live_trading=allow_live,
        dhan_live_order_enabled=live_enabled,
        dhan_client_id="configured-client" if client_present else "",
        dhan_access_token="configured-token" if token_present else "",
        live_approval_code="configured-code" if approval_present else "",
    )

    out = broker.place_order(_candidate(), _risk(), cfg)

    assert out["blocked"] is True
    assert out["status"] == EXPECTED_STATUS
    assert out["reason"] == EXPECTED_REASON
    assert out["execution_supported"] is False
    assert out["real_broker_order_path_called"] is False
    assert out["credentials_printed"] is False
    assert transport_calls == []


def test_legacy_payload_builder_is_quarantined():
    import app.dhan_broker as broker

    with pytest.raises(broker.LiveOrderExecutionDisabled, match=EXPECTED_REASON):
        broker.build_order_payload(_candidate(), _risk(), _cfg())


def test_low_level_block_survives_audit_failure(monkeypatch):
    import app.dhan_broker as broker

    monkeypatch.setattr(
        broker,
        "audit",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("audit unavailable")),
    )

    out = broker.place_order(_candidate(), _risk(), object())

    assert out["blocked"] is True
    assert out["status"] == EXPECTED_STATUS
    assert out["reason"] == EXPECTED_REASON
    assert out["audit_recorded"] is False
    assert out["real_broker_order_path_called"] is False


def test_dhan_health_never_advertises_execution_enabled():
    import app.dhan_broker as broker

    out = broker.health(
        _cfg(
            trading_mode="LIVE",
            allow_live_trading=True,
            dhan_live_order_enabled=True,
            dhan_client_id="configured-client",
            dhan_access_token="configured-token",
            live_approval_code="configured-code",
        )
    )

    assert out["connected"] is True
    assert out["live_order_enabled"] is False
    assert out["allow_live_trading"] is False
    assert out["execution_supported"] is False
    assert out["execution_status"] == EXPECTED_STATUS


def test_broker_router_live_path_cannot_reach_dhan_or_transport(monkeypatch):
    import app.broker_router as router

    transport_calls = _install_transport_bombs(monkeypatch)
    dhan_calls = []
    monkeypatch.setattr(router, "audit", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(router, "dhan_order", lambda *_args, **_kwargs: dhan_calls.append(True))

    out = router.place_order(
        _candidate(),
        _risk(),
        _cfg(trading_mode="LIVE", allow_live_trading=True, dhan_live_order_enabled=True),
    )

    assert out == {"blocked": True, "reason": "LIVE_ROUTE_BLOCKED_BY_PAPER_SAFETY"}
    assert dhan_calls == []
    assert transport_calls == []


def test_broker_router_preserves_paper_dispatch(monkeypatch):
    import app.broker_router as router

    paper_calls = []

    def paper_stub(candidate, risk):
        paper_calls.append((candidate, risk))
        return {"mode": "PAPER", "status": "FILLED", "order_id": "PAPER-TEST"}

    monkeypatch.setattr(router, "paper_order", paper_stub)
    out = router.place_order(_candidate(), _risk(), _cfg())

    assert out["mode"] == "PAPER"
    assert out["status"] == "FILLED"
    assert paper_calls == [(_candidate(), _risk())]


def test_api_agent_bridge_uses_only_paper_execution_path(monkeypatch, tmp_path):
    import app.agent_bridge as bridge
    import app.api_server as api
    import app.dhan_broker as dhan_broker

    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    transport_calls = _install_transport_bombs(monkeypatch)
    dhan_calls = []
    paper_calls = []

    monkeypatch.setattr(
        dhan_broker,
        "place_order",
        lambda *_args, **_kwargs: dhan_calls.append(True),
    )
    monkeypatch.setattr(
        bridge,
        "paper_order",
        lambda candidate, risk: paper_calls.append((candidate, risk))
        or {"mode": "PAPER", "status": "FILLED", "order_id": "PAPER-API-TEST"},
    )
    cfg = _cfg()
    monkeypatch.setattr(api, "load_config", lambda: cfg)
    monkeypatch.setattr(api, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    monkeypatch.setattr(bridge, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    monkeypatch.setattr(
        api,
        "validate",
        lambda *_args, **_kwargs: {
            "approved": True,
            "reason": "test-only approved risk",
            "quantity": 1,
            "risk_per_share": 1.0,
        },
    )

    candidate = api.paperclip_agent_bridge_create_candidate(
        api.SyntheticCandidateBody(
            symbol="RELIANCE",
            exchange_segment="NSE_EQ",
            product_type="INTRADAY",
            direction="BUY",
            strategy="HARD_DISABLE_API_TEST",
            strategy_grade="TEST_ONLY",
            entry_price=100.0,
            stop_loss=99.0,
            target=102.0,
            quantity=1,
            planned_rr=2.0,
            confidence=80,
            change_pct=0.5,
            risk_summary="test-only candidate",
        )
    )
    api.paperclip_war_room_final_decision(
        api.FinalDecisionBody(
            session_id="S1",
            candidate_id=candidate["candidate_id"],
            decision="APPROVE",
            candidate_created_by="Strategy Arbiter Agent",
            candidate_approved_by="Risk Sovereign Agent",
            creator_role="strategy-arbiter",
            approver_role="risk",
        )
    )
    out = api.paperclip_agent_bridge_approve(
        candidate["candidate_id"],
        api.DecisionBody(approval_agent="Risk Sovereign Agent", reason="paper-path verification"),
    )

    assert out["ok"] is True
    assert len(paper_calls) == 1
    assert dhan_calls == []
    assert transport_calls == []


def test_release_gate_contains_no_real_dhan_order_endpoint_or_transport():
    production_files = [
        *sorted((ROOT / "app").rglob("*.py")),
        *sorted((ROOT / "scripts").rglob("*.py")),
        ROOT / "setup_engine.py",
    ]
    endpoint = "https://api.dhan.co/v2/orders"
    endpoint_path = "/v2/orders"

    for path in production_files:
        source = path.read_text()
        assert endpoint not in source, f"real Dhan order endpoint found in {path}"
        assert endpoint_path not in source, f"real Dhan order path found in {path}"
        tree = ast.parse(source, filename=str(path))
        for node in ast.walk(tree):
            static_value = _static_string(node)
            if static_value is not None:
                assert endpoint_path not in static_value, f"constructed Dhan order path found in {path}"

    broker_path = ROOT / "app" / "dhan_broker.py"
    tree = ast.parse(broker_path.read_text(), filename=str(broker_path))
    forbidden_imports = {"requests", "httpx", "urllib", "urllib3"}
    forbidden_calls = {"post", "put", "patch", "request", "send", "urlopen"}

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert not any(alias.name.split(".", 1)[0] in forbidden_imports for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert (node.module or "").split(".", 1)[0] not in forbidden_imports
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            assert node.func.attr not in forbidden_calls
