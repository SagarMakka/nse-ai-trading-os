from __future__ import annotations

import json
from datetime import datetime, timezone

from app import storage


def test_previous_day_final30_lock_cannot_greenlight_today(monkeypatch, tmp_path) -> None:
    import app.verified_final30_snapshot as vf

    monkeypatch.setattr(vf, "DATA", tmp_path)
    (tmp_path / "final_30_today.json").write_text(json.dumps({
        "date": "2026-07-08",
        "final_30_lock_status": "LOCKED",
        "final_30_count": 30,
        "final_30_symbols": [f"SYM{i}" for i in range(30)],
        "updated_at": "2026-07-08T10:00:00+00:00",
    }))

    lock = vf.final_30_lock_status("2026-07-09")
    snap = vf.build_verified_final30_snapshot("2026-07-09")

    assert lock["final_30_lock_status"] == vf.FINAL30_LOCKED_STALE_DATE
    assert lock["can_greenlight_today"] is False
    assert snap.snapshot_status == vf.FINAL30_DIAGNOSTIC_ONLY_STALE
    assert snap.trade_data_ready_count == 0
    assert snap.can_greenlight_today is False


def test_canonical_reconciler_does_not_greenlight_previous_date_lock(monkeypatch, tmp_path) -> None:
    from app.final30_truth import reconcile_final30_truth

    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    storage.write_json(
        "final_30_today.json",
        {
            "date": "2000-01-01",
            "final_30_lock_status": "LOCKED",
            "final_30_count": 30,
            "final_30_symbols": [f"SYM{i}" for i in range(30)],
            "updated_at": "2000-01-01T10:00:00+00:00",
        },
    )

    truth = reconcile_final30_truth(repair=True)

    assert truth["lock_status"] != "LOCKED"
    assert truth["can_greenlight_entries"] is False
    assert truth["trade_readiness_status"] in {"FINAL30_NOT_LOCKED", "FINAL30_DIAGNOSTIC_ONLY_STALE"}


def test_current_day_final30_with_missing_symbol_ltp_timestamp_not_trade_ready(monkeypatch, tmp_path) -> None:
    from app.trade_data_readiness import final30_trade_data_status

    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    symbol = "RELIANCE"
    now = datetime.now(timezone.utc).isoformat()
    storage.write_json("dhan_ltp_cache.json", {"timestamp": now, "prices": {symbol: 2500.0}})
    storage.write_json(
        "dhan_candle_cache.json",
        {symbol: {"fetched_at": now, "candles": [{"timestamp": now, "close": 1.0} for _ in range(5)]}},
    )

    out = final30_trade_data_status(
        [symbol],
        None,
        security_map={symbol: "SEC1"},
        allow_security_lookup=False,
    )

    assert out["trade_data_ready_count"] == 0
    assert out["final30_trade_data_status"] != "FINAL30_TRADE_DATA_READY"


def test_router_cache_global_timestamp_does_not_make_symbol_ltp_fresh(monkeypatch, tmp_path) -> None:
    from app.market_data_router import CacheMarketDataProvider, MarketDataRouter

    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    now = datetime.now(timezone.utc).isoformat()
    storage.write_json("dhan_ltp_cache.json", {"timestamp": now, "prices": {"INFY": 100.0}})
    storage.write_json("dhan_candle_cache.json", {})

    report = MarketDataRouter([CacheMarketDataProvider()], ltp_ttl_seconds=60).build_report(["INFY"])
    row = report.symbols[0]

    assert row.ltp_fresh is False
    assert row.quote is not None
    assert row.quote.stale_reason == "SYMBOL_LTP_EVENT_TIMESTAMP_AMBIGUOUS"
    assert report.ready_for_entry_count == 0
