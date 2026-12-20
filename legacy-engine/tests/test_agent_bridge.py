from datetime import timedelta
from types import SimpleNamespace

from app import storage
from app.agent_bridge import (
    create_candidate,
    create_synthetic_candidate,
    list_candidates,
    latest_candidate,
    approve_candidate_and_execute,
    reject_candidate,
    status_snapshot,
    audit_log,
)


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


def test_candidate_created_but_not_executed_without_approval(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    rec = create_candidate(_candidate(), _risk(), _cfg())
    assert rec["status"] == "PENDING"
    assert rec["linked_order_id"] is None


def test_candidate_expires_without_approval(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    rec = create_candidate(_candidate(), _risk(), _cfg())
    all_items = list_candidates()
    all_items[0]["expiry_time"] = (__import__("datetime").datetime.fromisoformat(rec["timestamp"]) - timedelta(seconds=1)).isoformat()
    storage.write_json("agent_bridge_candidates.json", all_items)
    refreshed = list_candidates()
    assert refreshed[0]["status"] == "EXPIRED"


def test_rejected_candidate_never_executes(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    rec = create_candidate(_candidate(), _risk(), _cfg())
    out = reject_candidate(rec["candidate_id"], "CTO", "Weak demo")
    assert out["ok"] is True
    approve = approve_candidate_and_execute(rec["candidate_id"], "CTO", "later", _cfg(), {"market_open": True}, _approve_risk)
    assert approve["blocked"] is True


def test_approved_executes_only_in_paper_mode(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    rec = create_candidate(_candidate(), _risk(), _cfg())
    blocked = approve_candidate_and_execute(rec["candidate_id"], "CTO", "go", _cfg(trading_mode="LIVE"), {"market_open": True}, _approve_risk)
    assert blocked["blocked"] is True


def test_live_flags_true_block_execution(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    rec = create_candidate(_candidate(), _risk(), _cfg())
    blocked = approve_candidate_and_execute(rec["candidate_id"], "CTO", "go", _cfg(allow_live_trading=True), {"market_open": True}, _approve_risk)
    assert blocked["blocked"] is True


def test_nse_eq_and_intraday_enforced(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    rec = create_candidate(_candidate(), _risk(), _cfg(dhan_exchange_segment="BSE_EQ", dhan_product_type="INTRADAY"))
    bad_seg = approve_candidate_and_execute(rec["candidate_id"], "CTO", "go", _cfg(), {"market_open": True}, _approve_risk)
    assert bad_seg["blocked"] is True

    _tmp_data(monkeypatch, tmp_path)
    rec2 = create_candidate(_candidate(symbol="INFY"), _risk(), _cfg(dhan_exchange_segment="NSE_EQ", dhan_product_type="CNC"))
    bad_prod = approve_candidate_and_execute(rec2["candidate_id"], "CTO", "go", _cfg(), {"market_open": True}, _approve_risk)
    assert bad_prod["blocked"] is True


def test_duplicate_candidate_and_order_blocked(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    c1 = create_candidate(_candidate(), _risk(), _cfg())
    c2 = create_candidate(_candidate(), _risk(), _cfg())
    assert c2["blocked"] is True

    import app.agent_bridge as bridge

    monkeypatch.setattr(bridge, "paper_order", lambda candidate, risk: {"order_id": "PAPER-SAME"})
    c3 = create_candidate(_candidate(symbol="TCS"), _risk(), _cfg())
    ok1 = approve_candidate_and_execute(c3["candidate_id"], "CTO", "go", _cfg(), {"market_open": True}, _approve_risk)
    assert ok1["ok"] is True

    c4 = create_candidate(_candidate(symbol="HDFCBANK"), _risk(), _cfg())
    blocked = approve_candidate_and_execute(c4["candidate_id"], "CTO", "go", _cfg(), {"market_open": True}, _approve_risk)
    assert blocked["blocked"] is True


def test_bridge_status_endpoint_shape(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    create_candidate(_candidate(), _risk(), _cfg())
    status = status_snapshot()
    assert status["policy_default"] == "REJECT_UNLESS_APPROVED"
    assert "counts" in status


def _synthetic_payload(**overrides):
    payload = {
        "symbol": "RELIANCE",
        "exchange_segment": "NSE_EQ",
        "product_type": "INTRADAY",
        "direction": "BUY",
        "strategy": "SYNTHETIC_BRIDGE_TEST",
        "strategy_grade": "TEST_ONLY",
        "entry_price": 1367,
        "stop_loss": 1362,
        "target": 1377,
        "quantity": 1,
        "planned_rr": 2.0,
        "confidence": 50,
        "change_pct": 0.0,
        "risk_summary": "Synthetic paper-only bridge test candidate",
    }
    payload.update(overrides)
    return payload


def test_synthetic_create_paper_mode_pending_no_auto_order(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    rec = create_synthetic_candidate(_synthetic_payload(), _cfg())
    assert rec["status"] == "PENDING"
    assert rec["linked_order_id"] is None
    assert latest_candidate()["candidate_id"] == rec["candidate_id"]
    assert storage.read_json("orders.json", []) == []


def test_synthetic_create_rejects_non_nse_eq(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    out = create_synthetic_candidate(_synthetic_payload(exchange_segment="BSE_EQ"), _cfg())
    assert out["blocked"] is True
    assert out["reason"].startswith("SCOPE_VIOLATION_NO_TRADE")


def test_synthetic_create_rejects_non_intraday(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    out = create_synthetic_candidate(_synthetic_payload(product_type="CNC"), _cfg())
    assert out["blocked"] is True
    assert out["reason"].startswith("SCOPE_VIOLATION_NO_TRADE")


def test_synthetic_create_rejects_live_flags(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    out = create_synthetic_candidate(_synthetic_payload(), _cfg(allow_live_trading=True))
    assert out["blocked"] is True
    out2 = create_synthetic_candidate(_synthetic_payload(), _cfg(dhan_live_order_enabled=True))
    assert out2["blocked"] is True


def test_reject_and_approve_paths_record_audit(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    rec = create_synthetic_candidate(_synthetic_payload(), _cfg())
    reject = reject_candidate(rec["candidate_id"], "CTO", "test reject")
    assert reject["ok"] is True
    import app.agent_bridge as bridge
    monkeypatch.setattr(bridge, "paper_order", lambda candidate, risk: {"order_id": "PAPER-MOCK"})
    rec2 = create_synthetic_candidate(_synthetic_payload(symbol="INFY"), _cfg())
    approve = approve_candidate_and_execute(rec2["candidate_id"], "CTO", "approve", _cfg(), {"market_open": True}, _approve_risk)
    assert approve["ok"] is True
    events = [entry.get("event") for entry in audit_log()]
    assert "AGENT_BRIDGE_REJECTED" in events
    assert "AGENT_BRIDGE_EXECUTED" in events


def test_api_create_candidate_and_latest(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.api_server as api_server
    monkeypatch.setattr(api_server, "load_config", lambda: _cfg())
    body = api_server.paperclip_agent_bridge_create_candidate(api_server.SyntheticCandidateBody(**_synthetic_payload()))
    assert body["status"] == "PENDING"
    latest = api_server.paperclip_agent_bridge_latest_candidate()["candidate"]
    assert latest["candidate_id"] == body["candidate_id"]
    assert storage.read_json("orders.json", []) == []


def test_agent_origin_candidate_pending_and_requires_approval(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.api_server as api_server
    monkeypatch.setattr(api_server, "load_config", lambda: _cfg())
    monkeypatch.setattr(api_server, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    import app.agent_bridge as bridge
    monkeypatch.setattr(bridge, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    payload = _synthetic_payload(
        symbol="RELIANCE",
        strategy="MOMENTUM_BREAKOUT_TEST",
        strategy_grade="AGENT_PAPER_TEST",
        origin="PAPERCLIP_AGENT",
        approval_required=True,
        confidence=80,
        planned_rr=1.5,
        change_pct=0.2,
    )
    body = api_server.paperclip_agent_bridge_create_candidate(api_server.SyntheticCandidateBody(**payload))
    assert body["status"] == "PENDING"
    assert body["origin"] == "PAPERCLIP_AGENT"
    assert body["strategy_grade"] == "AGENT_PAPER_TEST"
    assert body["approval_required"] is True


def test_agent_origin_candidate_rejected_market_closed(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.agent_bridge as bridge
    monkeypatch.setattr(bridge, "market_status", lambda: {"market_open": False, "session": "CLOSED"})
    out = create_synthetic_candidate(
        _synthetic_payload(
            strategy_grade="AGENT_PAPER_TEST",
            origin="PAPERCLIP_AGENT",
            confidence=80,
            planned_rr=2.0,
            change_pct=0.3,
        ),
        _cfg(),
    )
    assert out["blocked"] is True
    assert out["reason"].startswith("NO_TRADE")


def test_agent_origin_candidate_rejects_non_nse_or_non_intraday(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.agent_bridge as bridge
    monkeypatch.setattr(bridge, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    out_seg = create_synthetic_candidate(
        _synthetic_payload(
            exchange_segment="BSE_EQ",
            strategy_grade="AGENT_PAPER_TEST",
            origin="PAPERCLIP_AGENT",
            confidence=80,
            planned_rr=2.0,
            change_pct=0.3,
        ),
        _cfg(),
    )
    assert out_seg["blocked"] is True
    assert out_seg["reason"].startswith("SCOPE_VIOLATION_NO_TRADE")

    out_prod = create_synthetic_candidate(
        _synthetic_payload(
            product_type="CNC",
            strategy_grade="AGENT_PAPER_TEST",
            origin="PAPERCLIP_AGENT",
            confidence=80,
            planned_rr=2.0,
            change_pct=0.3,
        ),
        _cfg(),
    )
    assert out_prod["blocked"] is True
    assert out_prod["reason"].startswith("SCOPE_VIOLATION_NO_TRADE")


def test_agent_brain_endpoints_shape(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.api_server as api_server
    monkeypatch.setattr(api_server, "load_config", lambda: _cfg(symbols=["RELIANCE", "INFY"]))
    out = api_server.paperclip_agent_brain_market_snapshot()
    assert "trading_mode" in out
    assert "allowed_symbols" in out
    assert "scoring" in out
    assert all(item["suggested_action"] == "NO_TRADE" for item in out["scoring"])
    options = api_server.paperclip_agent_brain_strategy_options()
    names = [s["strategy_name"] for s in options["strategies"]]
    assert "DEMO_MOMENTUM" in names
    assert "MOMENTUM_BREAKOUT_TEST" in names
    assert "REVERSAL_TEST" in names
    assert "NO_TRADE" in names


def _daily_loss_payload(**overrides):
    payload = {
        "symbol": "RELIANCE",
        "exchange_segment": "NSE_EQ",
        "product_type": "INTRADAY",
        "direction": "BUY",
        "strategy": "MOMENTUM_BREAKOUT_TEST",
        "strategy_grade": "AGENT_PAPER_TEST",
        "entry_price": 100.0,
        "stop_loss": 99.0,
        "target": 102.0,
        "quantity": 1,
        "planned_rr": 2.0,
        "confidence": 80,
        "change_pct": 0.5,
        "risk_summary": "Test create_synthetic_candidate daily loss",
        "origin": "PAPERCLIP_AGENT",
        "approval_required": True,
    }
    payload.update(overrides)
    return payload


def test_agent_bridge_daily_loss_legacy_realized_pnl_breach(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.agent_bridge as bridge
    monkeypatch.setattr(bridge, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    monkeypatch.setattr(bridge, "daily_state", lambda: {"realized_pnl": -600, "trades": 0, "date": "2026-01-01"})
    out = create_synthetic_candidate(_daily_loss_payload(), _cfg(max_daily_loss=500))
    assert out["blocked"] is True
    assert "daily risk limit breached" in out["reason"]


def test_agent_bridge_daily_loss_net_realized_pnl_breach(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.agent_bridge as bridge
    monkeypatch.setattr(bridge, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    monkeypatch.setattr(bridge, "daily_state", lambda: {"net_realized_pnl": -600, "trades": 0, "date": "2026-01-01"})
    out = create_synthetic_candidate(_daily_loss_payload(), _cfg(max_daily_loss=500))
    assert out["blocked"] is True
    assert "daily risk limit breached" in out["reason"]


def test_agent_bridge_daily_loss_gross_realized_pnl_breach(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.agent_bridge as bridge
    monkeypatch.setattr(bridge, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    monkeypatch.setattr(bridge, "daily_state", lambda: {"gross_realized_pnl": -600, "trades": 0, "date": "2026-01-01"})
    out = create_synthetic_candidate(_daily_loss_payload(), _cfg(max_daily_loss=500))
    assert out["blocked"] is True
    assert "daily risk limit breached" in out["reason"]


def test_agent_bridge_daily_loss_both_within_limit_allows(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.agent_bridge as bridge
    monkeypatch.setattr(bridge, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    monkeypatch.setattr(
        bridge, "daily_state",
        lambda: {"gross_realized_pnl": -400, "net_realized_pnl": -400, "trades": 0, "date": "2026-01-01"},
    )
    out = create_synthetic_candidate(_daily_loss_payload(), _cfg(max_daily_loss=500))
    assert "candidate_id" in out
    assert out.get("status") == "PENDING"


def test_agent_bridge_daily_loss_invalid_values_safe(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.agent_bridge as bridge
    monkeypatch.setattr(bridge, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    monkeypatch.setattr(bridge, "daily_state", lambda: {"realized_pnl": "not-a-number", "trades": 0, "date": "2026-01-01"})
    out = create_synthetic_candidate(_daily_loss_payload(), _cfg(max_daily_loss=500))
    assert "candidate_id" in out
    assert out.get("status") == "PENDING"


def test_approve_candidate_response_always_has_ok(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.agent_bridge as bridge
    monkeypatch.setattr(bridge, "paper_order", lambda candidate, risk: {"order_id": "PAPER-OK"})
    rec = create_candidate(_candidate(), _risk(), _cfg())
    r = approve_candidate_and_execute(rec["candidate_id"], "CTO", "ok", _cfg(), {"market_open": True}, _approve_risk)
    assert "ok" in r
    assert r["ok"] is True


def test_approve_candidate_blocked_response_has_ok_false(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    rec = create_candidate(_candidate(), _risk(), _cfg())
    r = approve_candidate_and_execute(rec["candidate_id"], "CTO", "go", _cfg(trading_mode="LIVE"), {"market_open": True}, _approve_risk)
    assert "ok" in r
    assert r["ok"] is False
    assert r["blocked"] is True


def test_approve_candidate_not_found_response_has_ok_false(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    r = approve_candidate_and_execute("CAND-NONEXISTENT", "CTO", "go", _cfg(), {"market_open": True}, _approve_risk)
    assert "ok" in r
    assert r["ok"] is False
    assert r["blocked"] is True


def test_reject_candidate_response_always_has_ok(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    rec = create_candidate(_candidate(), _risk(), _cfg())
    r = reject_candidate(rec["candidate_id"], "CTO", "no")
    assert "ok" in r
    assert r["ok"] is True


def test_reject_candidate_blocked_response_has_ok_false(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    rec = create_candidate(_candidate(), _risk(), _cfg())
    reject_candidate(rec["candidate_id"], "CTO", "first")
    r = reject_candidate(rec["candidate_id"], "CTO", "second")
    assert "ok" in r
    assert r["ok"] is False
    assert r["blocked"] is True


def test_reject_candidate_not_found_response_has_ok_false(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    r = reject_candidate("CAND-NONEXISTENT", "CTO", "no")
    assert "ok" in r
    assert r["ok"] is False
    assert r["blocked"] is True


def test_agent_bridge_does_not_mutate_daily_state(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import copy
    original = {"realized_pnl": -400, "trades": 0, "date": "2026-01-01"}
    state = copy.deepcopy(original)
    import app.agent_bridge as bridge
    monkeypatch.setattr(bridge, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    monkeypatch.setattr(bridge, "daily_state", lambda: state)
    out = create_synthetic_candidate(_daily_loss_payload(), _cfg(max_daily_loss=500))
    assert state == original
    assert out.get("status") == "PENDING"
