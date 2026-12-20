from pathlib import Path
from types import SimpleNamespace

from app import storage


def _cfg(**overrides):
    base = dict(
        trading_mode="PAPER",
        allow_live_trading=False,
        dhan_live_order_enabled=False,
        dhan_client_id="client-secret",
        dhan_access_token="header.payload.signature",
        dhan_exchange_segment="NSE_EQ",
        dhan_product_type="INTRADAY",
        dhan_order_type="MARKET",
        data_provider="DHAN",
        symbols=["RELIANCE", "INFY"],
        live_approval_code="",
        max_trades_per_day=3,
        max_open_positions=1,
        max_risk_per_trade=500.0,
        max_daily_loss=1500.0,
        min_confidence=70,
        min_rr=1.2,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _tmp_data(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    storage.write_json("positions.json", [])
    storage.write_json("orders.json", [])
    storage.write_json("exchange_holidays.json", {"NSE_EQ": {"2026-05-28": "Bakri Id"}})


def test_journal_redacts_secret_keys(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    from app.journal import audit

    audit(
        "SECRET_TEST",
        {
            "access-token": "abc",
            "dhanClientId": "client",
            "nested": {"client_id": "cid", "ok": True},
        },
    )
    row = storage.read_json("audit_log.json", [])[-1]["payload"]
    assert row["access-token"] == "***REDACTED***"
    assert row["dhanClientId"] == "***REDACTED***"
    assert row["nested"]["client_id"] == "***REDACTED***"
    assert row["nested"]["ok"] is True


def test_dhan_live_order_execution_is_permanently_hard_disabled(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.dhan_broker as broker
    import requests

    transport_calls = []

    def fail_transport(*args, **kwargs):
        transport_calls.append((args, kwargs))
        raise AssertionError("real broker transport called")

    monkeypatch.setattr(requests, "post", fail_transport)
    monkeypatch.setattr(requests.sessions.Session, "request", fail_transport)
    out = broker.place_order(
        {"symbol": "RELIANCE", "direction": "BUY"},
        {"quantity": 1},
        _cfg(trading_mode="LIVE", allow_live_trading=True, dhan_live_order_enabled=True, live_approval_code="code"),
    )
    assert out["blocked"] is True
    assert out["status"] == "LIVE_ORDER_EXECUTION_HARD_DISABLED"
    assert out["reason"] == "REAL_DHAN_ORDER_EXECUTION_DISABLED_IN_PAPER_ONLY_REPOSITORY"
    assert out["real_broker_order_path_called"] is False
    assert transport_calls == []
    audit = storage.read_json("audit_log.json", [])[-1]["payload"]
    assert audit["status"] == "LIVE_ORDER_EXECUTION_HARD_DISABLED"
    assert audit["real_broker_order_path_called"] is False


def test_readiness_never_declares_live_ready_from_static_gates(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.readiness as readiness

    monkeypatch.setattr(readiness, "load_config", lambda: _cfg(trading_mode="LIVE", allow_live_trading=True, dhan_live_order_enabled=True, live_approval_code="code"))
    monkeypatch.setattr(readiness, "find_security_ids", lambda symbols: {"mapping": {s: "1" for s in symbols}, "missing": []})
    out = readiness.readiness_matrix()
    assert out["live_static_gates_ready"] is True
    assert out["live_trading_ready"] is False
    assert out["final_status"] == "LIVE_REQUIRES_OPERATOR_APPROVAL"


def test_loophole_report_market_closed_safe(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.operational_hardening as hardening
    import app.preflight as pf

    monkeypatch.setattr(hardening, "load_config", lambda: _cfg())
    monkeypatch.setattr(
        hardening,
        "preflight_matrix",
        lambda include_live=False: {
            "final_preflight_status": "PAPER_MARKET_CLOSED_SAFE",
            "calendar_status": "EXCHANGE_HOLIDAY",
            "provider_status": "MARKET_CLOSED",
            "trading_blockers": ["EXCHANGE_HOLIDAY"],
            "blockers": ["EXCHANGE_HOLIDAY"],
        },
    )
    monkeypatch.setattr(pf, "load_config", lambda: _cfg())
    monkeypatch.setattr(pf, "EXPECTED_PROJECT_ROOT", Path.cwd().resolve())
    out = hardening.loophole_report()
    assert out["loophole_report_status"] == "MARKET_CLOSED_SAFE"
    assert out["live_not_allowed"] is True
    assert out["secret_redaction_active"] is True
    assert out["paper_auto_approval_status"] == "STOPPED"
