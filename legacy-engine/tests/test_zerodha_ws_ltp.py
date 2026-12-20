from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app import storage
from app.zerodha_ws_ltp import ingest_zerodha_ltp_ticks, latest_zerodha_ws_ltp, zerodha_ws_health


def test_websocket_ltp_packet_updates_fresh_cache(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    now = datetime(2026, 7, 6, 4, 0, tzinfo=timezone.utc)

    ingest_zerodha_ltp_ticks(
        [{"instrument_token": 408065, "last_price": 1500.5}],
        {408065: "INFY"},
        now=now,
    )
    rows = latest_zerodha_ws_ltp(["INFY"], stale_seconds=5, now=now + timedelta(seconds=2))

    assert rows["INFY"]["ltp"] == 1500.5
    assert rows["INFY"]["source"] == "zerodha_ws"
    assert rows["INFY"]["raw_provider_status"] == "ZERODHA_WS_LTP"
    assert zerodha_ws_health(stale_seconds=5, now=now + timedelta(seconds=2))["status"] == "ZERODHA_WS_READY"


def test_websocket_stale_degrades_provider_cache(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    now = datetime(2026, 7, 6, 4, 0, tzinfo=timezone.utc)
    ingest_zerodha_ltp_ticks([{"instrument_token": 408065, "last_price": 1500.5}], {408065: "INFY"}, now=now)

    rows = latest_zerodha_ws_ltp(["INFY"], stale_seconds=5, now=now + timedelta(seconds=30))

    assert rows["INFY"]["raw_provider_status"] == "ZERODHA_WS_STALE"
    assert zerodha_ws_health(stale_seconds=5, now=now + timedelta(seconds=30))["status"] == "ZERODHA_WS_STALE"
