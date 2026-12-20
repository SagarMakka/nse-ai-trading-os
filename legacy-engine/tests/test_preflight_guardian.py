from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from app import storage


IST = ZoneInfo("Asia/Kolkata")


def _tmp_data(monkeypatch, tmp_path, holidays=True):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    if holidays:
        storage.write_json(
            "exchange_holidays.json",
            {
                "NSE_EQ": {"2026-05-28": "Bakri Id"},
                "NSE_FNO": {"2026-05-28": "Bakri Id"},
            },
        )
    master = tmp_path / "dhan_api_scrip_master.csv"
    master.write_text(
        "SEM_EXM_EXCH_ID,SEM_SEGMENT,SEM_SMST_SECURITY_ID,SEM_TRADING_SYMBOL,SEM_INSTRUMENT_NAME,SEM_TOT_TRADED_QTY\n"
        "NSE,E,1001,RELIANCE-EQ,EQUITY,5000000\n"
        "NSE,E,1002,INFY-EQ,EQUITY,4000000\n"
    )
    import app.instruments as instruments
    import app.universe as universe

    monkeypatch.setattr(instruments, "MASTER_PATH", master)
    monkeypatch.setattr(universe, "MASTER_PATH", master)


def _cfg(**overrides):
    base = dict(
        trading_mode="PAPER",
        allow_live_trading=False,
        dhan_live_order_enabled=False,
        dhan_client_id="client",
        dhan_access_token="header.payload.signature",
        dhan_exchange_segment="NSE_EQ",
        dhan_product_type="INTRADAY",
        data_provider="DHAN",
        symbols=["RELIANCE", "INFY"],
        live_approval_code="",
    )
    base.update(overrides)
    return SimpleNamespace(**base)


class _Response:
    status_code = 200

    def __init__(self, body):
        self._body = body

    def raise_for_status(self):
        return None

    def json(self):
        return self._body


def test_calendar_holiday_weekend_outside_open_and_unknown(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    from app.exchange_calendar import calendar_status

    assert calendar_status("NSE_EQ", datetime(2026, 5, 28, 10, 0, tzinfo=IST))["calendar_status"] == "EXCHANGE_HOLIDAY"
    assert calendar_status("NSE_FNO", datetime(2026, 5, 28, 10, 0, tzinfo=IST))["calendar_status"] == "EXCHANGE_HOLIDAY"
    assert calendar_status("NSE_EQ", datetime(2026, 5, 30, 10, 0, tzinfo=IST))["calendar_status"] == "WEEKEND_CLOSED"
    assert calendar_status("NSE_EQ", datetime(2026, 5, 29, 8, 0, tzinfo=IST))["calendar_status"] == "PRE_MARKET_PREP"
    assert calendar_status("NSE_EQ", datetime(2026, 5, 29, 10, 0, tzinfo=IST))["calendar_status"] == "MARKET_OPEN"

    _tmp_data(monkeypatch, tmp_path / "missing", holidays=False)
    assert calendar_status("NSE_EQ", datetime(2026, 5, 29, 10, 0, tzinfo=IST))["calendar_status"] == "UNKNOWN_CALENDAR"


def test_market_holiday_skips_dhan_call(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.dhan_market_data as dhan

    dhan.reset_dhan_ltp_runtime_state()
    monkeypatch.setattr(dhan, "calendar_status", lambda _segment="NSE_EQ": {"calendar_status": "EXCHANGE_HOLIDAY", "market_session_status": "EXCHANGE_HOLIDAY", "market_open": False})
    calls = {"count": 0}

    def _post(*args, **kwargs):
        calls["count"] += 1
        return _Response({"data": {"NSE_EQ": {}}})

    monkeypatch.setattr(dhan.requests, "post", _post)
    snap = dhan.get_dhan_ltp_snapshot(["RELIANCE", "INFY"], _cfg())
    assert calls["count"] == 0
    assert snap["provider_status"] == "MARKET_CLOSED"
    assert snap["provider_failure_reason"] == "EXCHANGE_HOLIDAY"


def test_bundled_ltp_request_one_call_for_many_symbols(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.dhan_market_data as dhan

    dhan.reset_dhan_ltp_runtime_state()
    monkeypatch.setattr(dhan, "calendar_status", lambda _segment="NSE_EQ": {"calendar_status": "MARKET_OPEN", "market_session_status": "MARKET_OPEN", "market_open": True})
    calls = []

    def _post(url, headers, json, timeout):
        calls.append(json)
        event = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
        return _Response(
            {
                "status": "success",
                "data": {
                    "NSE_EQ": {
                        "1001": {"last_price": 1200, "last_trade_time": event},
                        "1002": {"last_price": 1500, "last_trade_time": event},
                    }
                },
            }
        )

    monkeypatch.setattr(dhan.requests, "post", _post)
    snap = dhan.get_dhan_ltp_snapshot(["RELIANCE", "INFY"], _cfg(), force_refresh=True)
    assert len(calls) == 1
    assert calls[0] == {"NSE_EQ": [1001, 1002]}
    assert snap["provider_status"] == "OK"


def test_preflight_market_closed_safe_and_live_blocked(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.preflight as pf
    import app.dhan_market_data as dhan

    monkeypatch.setattr(pf, "load_config", lambda: _cfg())
    monkeypatch.setattr(pf, "calendar_status", lambda _segment="NSE_EQ": {"calendar_status": "EXCHANGE_HOLIDAY", "market_session_status": "EXCHANGE_HOLIDAY", "market_open": False})
    monkeypatch.setattr(dhan, "calendar_status", lambda _segment="NSE_EQ": {"calendar_status": "EXCHANGE_HOLIDAY", "market_session_status": "EXCHANGE_HOLIDAY", "market_open": False})
    out = pf.preflight_matrix()
    assert out["final_preflight_status"] == "PAPER_MARKET_CLOSED_SAFE"
    assert out["calendar_status"] == "EXCHANGE_HOLIDAY"
    assert out["live_not_allowed"] is True
    assert out["live_readiness_status"] == "LIVE_BLOCKED"


def test_issue_runner_classification_and_agent_health(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    from app.preflight import issue_runner_status, agent_health_matrix

    storage.write_json("paperclip_issue_runner.json", {"status": "NO_LIVE_EXECUTION_PATH"})
    issue = issue_runner_status()
    assert issue["classification"] == "NO_LIVE_EXECUTION_PATH"
    assert issue["should_retry"] is False
    assert issue["is_blocking_trading"] is False
    health = agent_health_matrix({"blockers": ["NO_DATA"], "paperclip_runtime_status": "RUNTIME_OK", "provider_status": "NO_DATA", "calendar_status": "MARKET_OPEN", "risk_status": "PASS"})
    assert health["status"] == "BLOCKED"
    assert health["blocked_count"] > 0
