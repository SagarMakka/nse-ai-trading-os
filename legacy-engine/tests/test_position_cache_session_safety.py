from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo


IST = ZoneInfo("Asia/Kolkata")


def test_previous_day_ltp_cache_is_not_fresh(monkeypatch):
    from app import position_manager as pm

    old_ts = (datetime.now(IST) - timedelta(days=1)).astimezone(timezone.utc).isoformat()
    monkeypatch.setattr(pm, "read_json", lambda name, default: {"timestamp": old_ts, "prices": {"INFY": 100.0}} if name == "dhan_ltp_cache.json" else default)

    ctx = pm._latest_ltp_context("INFY", None)

    assert ctx["price"] == 100.0
    assert ctx["fresh"] is False


def test_same_day_ltp_cache_without_symbol_timestamp_is_not_fresh(monkeypatch):
    from app import position_manager as pm

    now_ts = datetime.now(timezone.utc).isoformat()
    monkeypatch.setattr(pm, "read_json", lambda name, default: {"timestamp": now_ts, "prices": {"INFY": 100.0}} if name == "dhan_ltp_cache.json" else default)

    ctx = pm._latest_ltp_context("INFY", None)

    assert ctx["price"] == 100.0
    assert ctx["fresh"] is False
    assert ctx["freshness_reason"] == "SYMBOL_LTP_TIMESTAMP_MISSING"


def test_same_day_symbol_ltp_timestamp_can_be_fresh(monkeypatch):
    from app import position_manager as pm

    received = datetime.now(timezone.utc)
    event = received - timedelta(seconds=1)
    monkeypatch.setattr(
        pm,
        "read_json",
        lambda name, default: {
            "timestamp": received.isoformat(),
            "prices": {"INFY": 100.0},
            "price_timestamps": {"INFY": event.isoformat()},
            "price_received_timestamps": {"INFY": received.isoformat()},
            "price_timestamp_sources": {"INFY": "DHAN_LAST_TRADE_TIME"},
            "price_timestamp_ambiguous": {"INFY": False},
        } if name == "dhan_ltp_cache.json" else default,
    )

    ctx = pm._latest_ltp_context("INFY", None)

    assert ctx["fresh"] is True
